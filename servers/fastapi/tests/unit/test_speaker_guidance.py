from utils.llm_calls.generate_speaker_notes import get_speaker_note_messages
from utils.speaker_guidance import MATERIAL_BUDGET, SpeakerGuidance


def test_short_guidance_includes_all_references_and_only_the_current_original_note():
    guidance = SpeakerGuidance(
        text="Emphasize the date.",
        material=[{"name": "brief.pdf", "text": "The release is on June 10."}],
        source_notes={0: "Mention the pilot.", 1: "Thank the team."},
    )
    _, user = get_speaker_note_messages(
        slides=[{"title": "Release"}, {"title": "Closing"}],
        index=0,
        deck_title="Launch",
        language="English",
        guidance=guidance,
    )
    assert "# Speaker Guidance:\nEmphasize the date." in user.content
    assert "# Reference Material:\nbrief.pdf\nThe release is on June 10." in user.content
    assert "# Original Presenter Note:\nMention the pilot." in user.content
    assert "Thank the team." not in user.content


def test_long_reference_retrieves_late_unicode_matches_in_source_order():
    guidance = SpeakerGuidance(
        text="",
        material=[
            {"name": "background.txt", "text": "Background context. " * 900},
            {"name": "briefing.txt", "text": ("Distribución local. " * 110) + "Distribución internacional."},
        ],
        source_notes={},
    )
    selected = guidance.references_for("DISTRIBUCIÓN")
    assert len(selected) <= MATERIAL_BUDGET
    assert "Distribución internacional." in selected
    assert selected.index("background.txt") < selected.index("briefing.txt")
    assert selected.index("Distribución local.") < selected.index("Distribución internacional.")


SCRIPT = (
    "Recorded at the webinar.\n"
    "SLIDE 1: Why\nEhm, everything stays inside the system.\n"
    "SLIDE 2: Terms\nCourses become editions.\n"
    "SLIDE 3: Steps\nThere are five steps. Two cannot be undone.\n"
)
DECK = [{"title": "Why"}, {"title": "Presenter"}, {"title": "Terms"}, {"title": "Steps"}, {"title": "Undo"}]
RANGES = {0: [0, 1], 1: [], 2: [1, 2], 3: [2, 3], 4: [3, 4]}


def _scripted_guidance(script_ranges, source_notes=None):
    return SpeakerGuidance(
        text="Keep my words.",
        material=[
            {"name": "talk.txt", "text": SCRIPT},
            {"name": "brief.pdf", "text": "Launch is on June 10."},
        ],
        source_notes=source_notes or {},
        script_ranges=script_ranges,
    )


def _messages(guidance, index):
    return get_speaker_note_messages(
        slides=DECK, index=index, deck_title="Connector", language="Italian", guidance=guidance
    )


def test_without_script_ranges_a_script_file_is_ordinary_reference_material():
    guidance = SpeakerGuidance(
        text="", material=[{"name": "talk.txt", "text": SCRIPT}], source_notes={}
    )
    assert guidance.script is None
    assert "Courses become editions." in guidance.references_for("Why")


def test_the_script_file_is_kept_out_of_the_reference_material():
    guidance = _scripted_guidance(RANGES)

    assert [part.title for part in guidance.script.parts] == ["Why", "Terms", "Steps"]
    references = guidance.references_for("Terms")
    assert "Launch is on June 10." in references
    assert "talk.txt\nRecorded at the webinar." in references
    assert "Courses become editions." not in references


def test_a_scripted_slide_is_rewritten_from_its_own_sentences_without_shrinking():
    system, user = _messages(_scripted_guidance(RANGES, source_notes={3: "Old PowerPoint note."}), 3)

    assert "Rewrite it so it" in system.content
    assert "Do not summarize or condense" in system.content
    assert "# Speaker Guidance:\nKeep my words." in user.content
    assert (
        "# Presenter Script For This Slide: START\nThere are five steps.\n"
        "# Presenter Script For This Slide: END" in user.content
    )
    assert "The script for this slide is about 4 words" in user.content
    assert "at most 300 characters" in user.content
    assert "# Reference Material" not in user.content
    assert "Old PowerPoint note." not in user.content


def test_a_scripted_slide_sees_its_neighbours_script_so_it_does_not_repeat_it():
    system, user = _messages(_scripted_guidance(RANGES), 3)

    assert "# Previous Slide's Script (already said):\nCourses become editions." in user.content
    assert "# Next Slide's Script (said there, not here):\nTwo cannot be undone." in user.content
    assert "do not repeat" in system.content.lower()


def test_a_slide_spanning_parts_keeps_their_paragraphs():
    guidance = _scripted_guidance({0: [0, 2], 1: [], 2: [], 3: [2, 4], 4: []})

    assert guidance.script_text(0) == "Ehm, everything stays inside the system.\n\nCourses become editions."
    assert guidance.script_text(3) == "There are five steps. Two cannot be undone."
    assert guidance.script_text(1) == ""


def test_an_added_slide_bridges_the_script_around_it():
    ranges = {position: span for position, span in RANGES.items() if position != 1}
    system, user = _messages(_scripted_guidance(ranges), 1)

    assert "Edit it; do not rewrite or summarize it" not in system.content
    assert "# Presenter Script Before This Slide:\nEhm, everything stays inside the system." in user.content
    assert "# Presenter Script After This Slide:\nCourses become editions." in user.content
    assert "has no part of the presenter's script" in user.content
    assert "never repeat a greeting, closing or announcement" in user.content
    assert "Launch is on June 10." in user.content


def test_a_script_that_no_slide_takes_is_read_as_reference_material():
    guidance = _scripted_guidance({0: [], 1: [], 2: [], 3: [], 4: []})

    assert guidance.script is None
    assert "Courses become editions." in guidance.references_for("Terms")
    _, user = _messages(guidance, 1)
    assert "# Added Slide" not in user.content

