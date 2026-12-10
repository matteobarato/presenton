import asyncio
from types import SimpleNamespace

import pytest

from api.v1.ppt.endpoints.presentation import (
    _apply_speaker_notes,
    _speaker_note_deck_context,
)
from models.sql.presentation import PresentationModel
from models.sql.slide import SlideModel
from utils.llm_calls.generate_speaker_notes import (
    SPEAKER_NOTE_MAX_CHARACTERS,
    extract_slide_content_text,
    SPEAKER_NOTE_MAX_CONTEXT_CHARACTERS,
    _deck_context,
    generate_speaker_note,
    generate_speaker_notes,
)


def _smart_slide_html(title="Slide", slide_type="content", body="Revenue grew 12%"):
    return (
        f'<section data-slide-type="{slide_type}" data-slide-title="{title}" '
        'class="relative h-[720px] w-[1280px] overflow-hidden">'
        f"<h1>{title}</h1><p>{body}</p></section>"
    )


def _outline():
    return [
        {
            "title": "Cover",
            "slide_type": "title",
            "html": _smart_slide_html("Cover", "title", "Cover keynote framing"),
        },
        {"title": "Growth", "slide_type": "content", "html": _smart_slide_html("Growth")},
    ]


def _patch_client(monkeypatch, generate):
    monkeypatch.setattr(
        "utils.llm_calls.generate_speaker_notes.get_client",
        lambda **_kwargs: object(),
    )
    monkeypatch.setattr(
        "utils.llm_calls.generate_speaker_notes.get_llm_config",
        lambda **_kwargs: SimpleNamespace(),
    )
    monkeypatch.setattr(
        "utils.llm_calls.generate_speaker_notes.get_model",
        lambda: "note-model",
    )
    monkeypatch.setattr(
        "utils.llm_calls.generate_speaker_notes."
        "generate_structured_with_schema_retries",
        generate,
    )


def test_deck_context_stays_within_its_character_budget():
    slides = [
        {
            "title": f"Topic-{index:02d}",
            "slide_type": "content",
            "html": _smart_slide_html(body="detail " * 400),
        }
        for index in range(40)
    ]
    context = _deck_context(slides, current_index=38)
    assert len(context) <= SPEAKER_NOTE_MAX_CONTEXT_CHARACTERS
    # Late slides must not disappear when early slides exhaust the budget.
    for index in range(40):
        assert f"Topic-{index:02d}" in context


@pytest.mark.parametrize(
    "value", [None, 42, {"text": "Not narration"}, " \n ", "x" * (SPEAKER_NOTE_MAX_CHARACTERS + 1)]
)
def test_invalid_model_output_is_not_spoken_or_truncated(monkeypatch, value):
    async def fake_generate(_client, _model, **_kwargs):
        return {"speaker_note": value}

    _patch_client(monkeypatch, fake_generate)
    note = asyncio.run(
        generate_speaker_note(
            slides=_outline(), index=0, deck_title="Review", language="English"
        )
    )
    assert note == ""


@pytest.mark.parametrize("note", ["A short complete thought.", "a" * 499 + "."])
def test_complete_notes_need_no_padding_and_allow_the_length_boundary(monkeypatch, note):
    async def fake_generate(_client, _model, **_kwargs):
        return {"speaker_note": f"  {note}\n"}

    _patch_client(monkeypatch, fake_generate)
    result = asyncio.run(
        generate_speaker_note(
            slides=_outline(), index=0, deck_title="Review", language="English"
        )
    )
    assert result == note
    assert len(result) <= SPEAKER_NOTE_MAX_CHARACTERS


@pytest.mark.parametrize(
    "verbosity,maximum", [("low", 1000), ("medium", 1800), ("high", 2600), ("very-high", 4500)]
)
def test_note_length_limits_preserve_complete_output_without_truncation(
    monkeypatch, verbosity, maximum
):
    async def generate(value):
        async def fake_generate(_client, _model, **_kwargs):
            return {"speaker_note": value}

        _patch_client(monkeypatch, fake_generate)
        return await generate_speaker_note(
            slides=_outline(), index=0, deck_title="Review",
            language="English", verbosity=verbosity,
        )

    complete = "a" * (maximum - 1) + "."
    assert asyncio.run(generate(complete)) == complete
    assert asyncio.run(generate(complete + "x")) == ""

def test_generate_speaker_notes_skips_slides_that_fail(monkeypatch):
    reviews = []

    async def fake_generate(_client, _model, **kwargs):
        if "notes" in kwargs["json_schema"]["properties"]:
            reviews.append(kwargs["json_schema"]["properties"]["notes"]["required"])
            return {"notes": {"1": "Growth comes from stronger repeat purchases."}}
        prompt = kwargs["messages"][1].content
        if "Position: 1 of 2" in prompt:
            raise RuntimeError("model unavailable")
        return {"speaker_note": "Walk through the growth drivers."}

    _patch_client(monkeypatch, fake_generate)

    notes = asyncio.run(
        generate_speaker_notes(
            slides=_outline(),
            deck_title="Annual Review",
            language="English",
        )
    )

    assert reviews == [["1"]]
    assert notes == {1: "Growth comes from stronger repeat purchases."}


@pytest.mark.parametrize(
    "review",
    [
        {},
        {"notes": {"0": "Only half the deck."}},
        {"notes": {"0": "Changed.", "1": "Changed.", "2": "Unauthorized change."}},
        {"notes": {"0": "Changed.", "1": "   "}},
        {"notes": {"0": "Changed.", "1": 123}},
        {"notes": {"0": "Changed.", "1": "x" * (SPEAKER_NOTE_MAX_CHARACTERS + 1)}},
        RuntimeError("editor unavailable"),
    ],
)
def test_invalid_editorial_result_keeps_all_complete_drafts(monkeypatch, review):
    async def fake_generate(_client, _model, **kwargs):
        if "notes" in kwargs["json_schema"]["properties"]:
            if isinstance(review, Exception):
                raise review
            return review
        return {"speaker_note": "A complete draft that must not be lost."}

    _patch_client(monkeypatch, fake_generate)
    notes = asyncio.run(
        generate_speaker_notes(
            slides=_outline(), deck_title="Review", language="English"
        )
    )
    assert notes == {
        0: "A complete draft that must not be lost.",
        1: "A complete draft that must not be lost.",
    }


def test_editor_cannot_overwrite_unselected_notes(monkeypatch):
    known_notes = {0: "Hand-written opening."}

    async def fake_generate(_client, _model, **kwargs):
        if "notes" in kwargs["json_schema"]["properties"]:
            return {"notes": {"0": "Unwanted rewrite.", "1": "Edited closing."}}
        return {"speaker_note": "Complete closing draft."}

    _patch_client(monkeypatch, fake_generate)
    notes = asyncio.run(
        generate_speaker_notes(
            slides=_outline(),
            deck_title="Review",
            language="English",
            indexes=[1, 1, -1, 5],
            known_notes=known_notes,
        )
    )
    assert notes == {1: "Complete closing draft."}
    assert known_notes == {0: "Hand-written opening."}


def test_cancellation_during_review_propagates(monkeypatch):
    async def fake_generate(_client, _model, **kwargs):
        if "notes" in kwargs["json_schema"]["properties"]:
            raise asyncio.CancelledError
        return {"speaker_note": "Complete narration."}

    _patch_client(monkeypatch, fake_generate)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            generate_speaker_notes(
                slides=_outline(), deck_title="Review", language="English"
            )
        )


def test_generate_speaker_notes_without_targets_makes_no_calls(monkeypatch):
    async def fail(_client, _model, **_kwargs):
        raise AssertionError("no speaker note call expected")

    _patch_client(monkeypatch, fail)

    assert (
        asyncio.run(
            generate_speaker_notes(
                slides=_outline(),
                deck_title="Annual Review",
                language="English",
                indexes=[],
            )
        )
        == {}
    )


def _smart_slide_model(index, title, speaker_note=None):
    return SlideModel(
        presentation="11111111-1111-1111-1111-111111111111",
        layout_group="smart-html",
        layout="smart-html",
        index=index,
        content={"title": title},
        html_content=_smart_slide_html(title, "title" if index == 0 else "content"),
        speaker_note=speaker_note,
    )


def test_apply_speaker_notes_only_fills_missing_notes(monkeypatch):
    slides = [
        _smart_slide_model(0, "Cover", "Existing note"),
        _smart_slide_model(1, "Growth"),
        _smart_slide_model(2, "Closing", "   "),
    ]
    presentation = PresentationModel(
        content="Annual review",
        n_slides=3,
        language="English",
        title="Annual Review",
        layout=None,
        fonts=None,
        include_title_slide=True,
    )
    captured = {}

    async def fake_notes(**kwargs):
        captured.update(kwargs)
        return {1: "Cover the growth drivers.", 2: "Close on next steps."}

    monkeypatch.setattr(
        "api.v1.ppt.endpoints.presentation.generate_speaker_notes",
        fake_notes,
    )

    updated = asyncio.run(
        _apply_speaker_notes(slides, presentation, deck_title="Annual Review")
    )

    assert captured["indexes"] == [1, 2]
    assert captured["known_notes"] == {0: "Existing note"}
    assert captured["language"] == "English"
    assert [slide["slide_type"] for slide in captured["slides"]] == [
        "title",
        "content",
        "content",
    ]
    assert [slide.index for slide in updated] == [1, 2]
    assert slides[0].speaker_note == "Existing note"
    assert slides[1].speaker_note == "Cover the growth drivers."
    assert slides[2].speaker_note == "Close on next steps."


def test_apply_speaker_notes_is_a_noop_when_every_slide_has_one(monkeypatch):
    slides = [_smart_slide_model(0, "Cover", "Existing note")]
    presentation = PresentationModel(
        content="Annual review",
        n_slides=1,
        language="English",
        title="Annual Review",
        layout=None,
        fonts=None,
        include_title_slide=True,
    )

    async def fail(**_kwargs):
        raise AssertionError("no speaker note generation expected")

    monkeypatch.setattr(
        "api.v1.ppt.endpoints.presentation.generate_speaker_notes",
        fail,
    )

    assert (
        asyncio.run(
            _apply_speaker_notes(slides, presentation, deck_title="Annual Review")
        )
        == []
    )


def test_extract_slide_content_text_reads_template_copy_only():
    text = extract_slide_content_text(
        {
            "title": "Hiring plan",
            "items": [
                {"heading": "Engineering", "body": "8 roles"},
                {"heading": "Sales", "body": "3 roles"},
            ],
            "headcount": 11,
            "__image_url__": "https://cdn.example.com/hero.png",
            "__icon_url__": "/static/icons/team.svg",
            "__image_prompt__": "a team working",
            "__speaker_note__": "a stale note",
            "hero": {
                "image_url": "/app_data/images/hero.png",
                "image_prompt": "English art direction, not visible slide copy",
            },
            "card_icon": {
                "icon_url": "/static/icons/team.svg",
                "icon_query": "team collaboration",
            },
            "is_dark": True,
            "subtitle": None,
        }
    )

    assert text == "Hiring plan Engineering 8 roles Sales 3 roles 11"




def _imported_slide_model(index, speaker_note=None):
    return SlideModel(
        presentation="11111111-1111-1111-1111-111111111111",
        layout_group="imported",
        layout="imported",
        index=index,
        content={},
        ui={
            "elements": [
                {"type": "text", "runs": [{"text": "Title"}]},
                {"type": "text-list", "items": ["One", "Two"]},
            ]
        },
        speaker_note=speaker_note,
    )


def test_imported_slide_context_reads_ui_text():
    context = _speaker_note_deck_context([_imported_slide_model(0)])

    assert context[0]["text"] == "Title\nOne\nTwo"
    assert context[0]["title"] == "Title"


def test_imported_slide_title_is_clipped_to_120_characters():
    slide = _imported_slide_model(0)
    slide.ui = {"elements": [{"type": "text", "runs": [{"text": "x" * 200}]}]}

    assert _speaker_note_deck_context([slide])[0]["title"] == "x" * 120


def test_template_slide_context_has_no_text_override():
    slide = SlideModel(
        presentation="11111111-1111-1111-1111-111111111111",
        layout_group="general",
        layout="general:intro",
        index=0,
        content={"title": "X"},
        ui={"elements": [{"type": "text", "runs": [{"text": "Other"}]}]},
    )

    context = _speaker_note_deck_context([slide])

    assert "text" not in context[0]
    assert context[0]["title"] == "X"


def test_existing_imported_notes_are_kept(monkeypatch):
    slides = [_imported_slide_model(0, "Existing note"), _imported_slide_model(1)]
    presentation = PresentationModel(
        content="Deck",
        n_slides=2,
        language="English",
        title="Deck",
        layout=None,
        fonts=None,
        include_title_slide=True,
    )
    captured = {}

    async def fake_notes(**kwargs):
        captured.update(kwargs)
        return {1: "Walk through the points."}

    monkeypatch.setattr(
        "api.v1.ppt.endpoints.presentation.generate_speaker_notes",
        fake_notes,
    )

    asyncio.run(_apply_speaker_notes(slides, presentation, deck_title="Deck"))

    assert captured["indexes"] == [1]
    assert slides[0].speaker_note == "Existing note"
    assert slides[1].speaker_note == "Walk through the points."


def _scripted_deck():
    from utils.speaker_guidance import SpeakerGuidance

    script = (
        "SLIDE 1: Cover\nWelcome, ehm, everyone.\n"
        "SLIDE 2: Growth\nGrowth came from repeat buyers.\n"
    )
    slides = [_outline()[0], {"title": "Presenter", "slide_type": "content"}, _outline()[1]]
    return slides, lambda script_ranges: SpeakerGuidance(
        text="",
        material=[{"name": "talk.txt", "text": script}],
        source_notes={},
        script_ranges=script_ranges,
    )


def test_review_rewrites_script_notes_too_without_moving_the_script(monkeypatch):
    slides, guidance = _scripted_deck()
    reviews = []
    long_script_note = "Growth came from repeat buyers. " * 90

    async def fake_generate(_client, _model, **kwargs):
        if "notes" in kwargs["json_schema"]["properties"]:
            reviews.append(kwargs)
            return {"notes": {"0": "Welcome to all of you.", "1": "Edited bridge.", "2": long_script_note}}
        prompt = kwargs["messages"][1].content
        if "Position: 1 of 3" in prompt:
            return {"speaker_note": "Welcome, everyone, here."}
        if "Position: 2 of 3" in prompt:
            return {"speaker_note": "Draft bridge."}
        return {"speaker_note": long_script_note}

    _patch_client(monkeypatch, fake_generate)
    notes = asyncio.run(
        generate_speaker_notes(
            slides=slides,
            deck_title="Review",
            language="English",
            guidance=guidance({0: [0, 1], 2: [1, 2]}),
        )
    )

    assert notes == {0: "Welcome to all of you.", 1: "Edited bridge.", 2: long_script_note.strip()}
    schema = reviews[0]["json_schema"]["properties"]["notes"]
    assert schema["required"] == ["0", "1", "2"]
    assert schema["properties"]["2"]["maxLength"] == 300
    assert schema["properties"]["1"]["maxLength"] == SPEAKER_NOTE_MAX_CHARACTERS
    system = reviews[0]["messages"][0].content
    assert "Never condense them" in system
    assert "never move content from one slide to another" in system
    assert '"slide_index": 0, "editable": true, "presenter_script": true' in reviews[0]["messages"][1].content


def test_a_review_that_shrinks_a_script_note_keeps_the_draft_for_that_slide(monkeypatch):
    slides, guidance = _scripted_deck()

    async def fake_generate(_client, _model, **kwargs):
        if "notes" in kwargs["json_schema"]["properties"]:
            return {"notes": {"0": "Only this.", "2": "One two three four five six seven eight."}}
        return {"speaker_note": "One two three four five six seven eight nine ten."}

    _patch_client(monkeypatch, fake_generate)
    notes = asyncio.run(
        generate_speaker_notes(
            slides=slides,
            deck_title="Review",
            language="English",
            indexes=[0, 2],
            guidance=guidance({0: [0, 1], 2: [1, 2]}),
        )
    )

    assert notes == {
        0: "One two three four five six seven eight nine ten.",
        2: "One two three four five six seven eight.",
    }


def _long_scripted_deck(count):
    from utils.speaker_guidance import SpeakerGuidance

    script = "".join(f"SLIDE {i + 1}: Topic {i}\nPoint number {i} stands.\n" for i in range(count))
    slides = [{"title": f"Topic {i}", "slide_type": "content"} for i in range(count)]
    guidance = SpeakerGuidance(
        text="",
        material=[{"name": "talk.txt", "text": script}],
        source_notes={},
        script_ranges={i: [i, i + 1] for i in range(count)},
    )
    return slides, guidance


def _window_reviews(monkeypatch, fail_window=None):
    reviews = []

    async def fake_generate(_client, _model, **kwargs):
        if "notes" in kwargs["json_schema"]["properties"]:
            required = kwargs["json_schema"]["properties"]["notes"]["required"]
            reviews.append((required, kwargs["messages"][1].content))
            if len(reviews) == fail_window:
                raise RuntimeError("editor unavailable")
            return {"notes": {key: f"Rewritten note number {key} here." for key in required}}
        position = kwargs["messages"][1].content.split("Position: ")[1].split(" of")[0]
        return {"speaker_note": f"Draft note number {int(position) - 1} here."}

    _patch_client(monkeypatch, fake_generate)
    return reviews


def test_a_long_scripted_deck_is_reviewed_a_few_slides_at_a_time(monkeypatch):
    slides, guidance = _long_scripted_deck(14)
    reviews = _window_reviews(monkeypatch)

    notes = asyncio.run(
        generate_speaker_notes(
            slides=slides, deck_title="Review", language="English", guidance=guidance
        )
    )

    assert [required for required, _ in reviews] == [
        [str(i) for i in range(0, 6)],
        [str(i) for i in range(6, 12)],
        ["12", "13"],
    ]
    # The next window reads the finished text of the one before it.
    assert (
        '"slide_index": 5, "editable": false, "presenter_script": true, '
        '"speaker_note": "Rewritten note number 5 here."' in reviews[1][1]
    )
    assert notes == {i: f"Rewritten note number {i} here." for i in range(14)}


def test_a_failed_review_window_keeps_only_its_own_drafts(monkeypatch):
    slides, guidance = _long_scripted_deck(8)
    _window_reviews(monkeypatch, fail_window=1)

    notes = asyncio.run(
        generate_speaker_notes(
            slides=slides, deck_title="Review", language="English", guidance=guidance
        )
    )

    assert notes[0] == "Draft note number 0 here."
    assert notes[7] == "Rewritten note number 7 here."


TALK = (
    "SLIDE 1: Cover\nWelcome, everyone.\n"
    "SLIDE 2: Growth\nGrowth came from repeat buyers.\n"
)


def _guided_deck(script_ranges=None, source=None):
    slides = [
        _smart_slide_model(0, "Cover"),
        _smart_slide_model(1, "Presenter"),
        _smart_slide_model(2, "Growth"),
    ]
    presentation = PresentationModel(
        content="Annual review",
        n_slides=3,
        language="English",
        title="Annual Review",
        source=source,
        layout=None,
        fonts=None,
        include_title_slide=True,
    )
    presentation.narration = {
        "voice": "alloy",
        "guidance": {
            "text": "",
            "material": [{"name": "talk.txt", "text": TALK}],
            "source_notes": {},
            "pending_slide_ids": [],
            **(
                {"script_ranges": {str(slides[p].id): span for p, span in script_ranges.items()}}
                if script_ranges is not None
                else {}
            ),
        },
    }
    return slides, presentation


def _capture_notes(monkeypatch):
    captured = []

    async def fake_notes(**kwargs):
        captured.append(kwargs)
        return {}

    monkeypatch.setattr("api.v1.ppt.endpoints.presentation.generate_speaker_notes", fake_notes)
    return captured


def _record_alignments(monkeypatch, result):
    alignments = []

    async def align(deck, script):
        alignments.append(([slide["title"] for slide in deck], len(script.parts)))
        return result

    monkeypatch.setattr("api.v1.ppt.endpoints.presentation.align_speaker_script", align)
    return alignments


def test_stored_ranges_follow_slide_ids_and_added_slides_have_no_talk(monkeypatch):
    slides, presentation = _guided_deck({0: [0, 1], 2: [1, 2]})
    captured = _capture_notes(monkeypatch)
    alignments = _record_alignments(monkeypatch, {})

    asyncio.run(_apply_speaker_notes(slides, presentation, deck_title="Annual Review"))

    guidance = captured[0]["guidance"]
    assert alignments == []
    assert guidance.script_ranges == {0: [0, 1], 2: [1, 2]}
    assert [guidance.is_scripted(index) for index in range(3)] == [True, False, True]


def test_a_deck_without_ranges_is_aligned_once_and_they_are_kept(monkeypatch):
    slides, presentation = _guided_deck()
    captured = _capture_notes(monkeypatch)
    alignments = _record_alignments(monkeypatch, {0: [0, 1], 1: [], 2: [1, 2]})

    asyncio.run(_apply_speaker_notes(slides, presentation, deck_title="Annual Review"))

    assert alignments == [(["Cover", "Presenter", "Growth"], 2)]
    assert captured[0]["guidance"].script_ranges == {0: [0, 1], 1: [], 2: [1, 2]}
    assert presentation.narration["voice"] == "alloy"
    assert presentation.narration["guidance"]["script_ranges"] == {
        str(slides[0].id): [0, 1],
        str(slides[1].id): [],
        str(slides[2].id): [1, 2],
    }


def test_ranges_from_slides_that_no_longer_exist_are_rebuilt(monkeypatch):
    slides, presentation = _guided_deck()
    presentation.narration["guidance"]["script_ranges"] = {"gone": [0, 2]}
    _capture_notes(monkeypatch)
    alignments = _record_alignments(monkeypatch, {0: [0, 1], 1: [], 2: [1, 2]})

    asyncio.run(_apply_speaker_notes(slides, presentation, deck_title="Annual Review"))

    assert len(alignments) == 1


def test_an_imported_deck_with_one_slide_per_part_needs_no_alignment(monkeypatch):
    slides, presentation = _guided_deck(source="pptx")
    del slides[1]
    captured = _capture_notes(monkeypatch)
    alignments = _record_alignments(monkeypatch, {})

    asyncio.run(_apply_speaker_notes(slides, presentation, deck_title="Annual Review"))

    assert alignments == []
    assert captured[0]["guidance"].script_ranges == {0: [0, 1], 1: [1, 2]}


def test_imported_slide_text_marked_decorative_is_still_read():
    slide = _imported_slide_model(0)
    slide.ui = {
        "elements": [
            {"type": "text", "decorative": True, "runs": [{"text": "IL CONNETTORE"}]},
            {"type": "text", "decorative": True, "runs": [{"text": "A cosa serve"}]},
        ]
    }

    context = _speaker_note_deck_context([slide])[0]

    assert context["title"] == "IL CONNETTORE"
    assert context["text"] == "IL CONNETTORE\nA cosa serve"


def test_a_review_that_swaps_a_script_notes_content_keeps_the_draft(monkeypatch):
    slides, guidance = _scripted_deck()
    draft = "Attendance registers, course files and mandatory presence must be confirmed first."
    reviews = []

    async def fake_generate(_client, _model, **kwargs):
        if "notes" in kwargs["json_schema"]["properties"]:
            reviews.append(kwargs["messages"][0].content)
            return {
                "notes": {
                    "0": "Confirm that the course files, attendance registers and mandatory presence are set first.",
                    "2": "Tick the checkbox, accept within one hour, then EduPLANWeb stores everything.",
                }
            }
        return {"speaker_note": draft}

    _patch_client(monkeypatch, fake_generate)
    notes = asyncio.run(
        generate_speaker_notes(
            slides=slides,
            deck_title="Review",
            language="English",
            indexes=[0, 2],
            guidance=guidance({0: [0, 1], 2: [1, 2]}),
        )
    )

    assert notes[0].startswith("Confirm that the course files")
    assert notes[2] == draft
    assert "comes from the script, not from the slide" in reviews[0]


def test_a_script_note_may_not_grow_far_beyond_its_script_but_is_never_lost(monkeypatch):
    from utils.speaker_guidance import SpeakerGuidance

    sentence = "Each lesson needs its delivery mode, declared on the course and on the lesson. "
    script = "SLIDE 1: Modes\n" + sentence * 10 + "\nSLIDE 2: Next\nMore.\n"
    guidance = SpeakerGuidance(
        text="",
        material=[{"name": "talk.txt", "text": script}],
        source_notes={},
        script_ranges={0: [0, 10], 1: [10, 11]},
    )
    schemas = []
    too_long = "word " * 700

    async def fake_generate(_client, _model, **kwargs):
        schemas.append(kwargs["json_schema"])
        return {"speaker_note": too_long}

    _patch_client(monkeypatch, fake_generate)
    note = asyncio.run(
        generate_speaker_note(
            slides=[{"title": "Modes"}, {"title": "Next"}],
            index=0,
            deck_title="Review",
            language="English",
            guidance=guidance,
        )
    )

    script_characters = len(guidance.script_text(0))
    assert schemas[0]["properties"]["speaker_note"]["maxLength"] == round(1.4 * script_characters)
    # The model ignored the limit: the note is kept, within the speech limit.
    assert note == too_long.strip()
