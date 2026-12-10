from utils.speaker_script import (
    ScriptPart,
    parse_script,
    positional_ranges,
    proportional_ranges,
    ranges_from_starts,
    script_sentences,
)


TRANSCRIPT = """Recorded at the spring webinar.

================================================================================
SLIDE 0: Why the connector exists
================================================================================
Ehm, everything happens inside the management system.

The regional platform is never opened.

================================================================================
SLIDE 1: Terms on both sides
================================================================================
Courses become editions, and lessons become calendar slots.
"""


def test_transcript_blocks_become_parts_in_document_order():
    script = parse_script(TRANSCRIPT)

    assert script is not None
    assert script.parts == [
        ScriptPart(
            title="Why the connector exists",
            text=(
                "Ehm, everything happens inside the management system.\n\n"
                "The regional platform is never opened."
            ),
        ),
        ScriptPart(
            title="Terms on both sides",
            text="Courses become editions, and lessons become calendar slots.",
        ),
    ]
    assert script.preamble == "Recorded at the spring webinar."


def test_common_marker_styles_are_recognised():
    text = "\n".join(
        [
            "## Slide 2 – Pricing",
            "Two plans.",
            "[Slide 3]",
            "No title here.",
            "**Diapositiva 4:** Prezzi",
            "Due piani.",
            "Folie 5. Preise",
            "Zwei Pläne.",
            "slide #6 - Wrap-up",
            "Thanks.",
        ]
    )

    script = parse_script(text)

    assert [(part.title, part.text) for part in script.parts] == [
        ("Pricing", "Two plans."),
        ("", "No title here."),
        ("Prezzi", "Due piani."),
        ("Preise", "Zwei Pläne."),
        ("Wrap-up", "Thanks."),
    ]


def test_prose_mentioning_slides_is_not_a_script():
    text = (
        "Slide 3 shows the revenue trend.\n"
        "The slide 4 table lists prices.\n"
        "See slide 5 for details.\n"
    )

    assert parse_script(text) is None


def test_a_single_marker_is_not_a_script():
    assert parse_script("SLIDE 1: Overview\nEverything in one block.") is None


def test_a_slide_with_nothing_to_say_keeps_its_place():
    script = parse_script("Slide 1: Cover\nSlide 2: Agenda\nThree topics today.")

    assert [part.text for part in script.parts] == ["", "Three topics today."]


def test_sentences_are_numbered_through_the_whole_script():
    script = parse_script(
        "SLIDE 1: A\nFirst point. Second point!\n\nThird point\n"
        "SLIDE 2: B\n"
        "SLIDE 3: C\nIs it done? Yes… it is.\n"
    )

    assert script_sentences(script) == [
        (0, "First point."),
        (0, "Second point!"),
        (0, "Third point"),
        (2, "Is it done?"),
        (2, "Yes…"),
        (2, "it is."),
    ]


def test_each_slide_runs_from_its_first_sentence_to_the_next_slides():
    starts = {0: -1, 1: 0, 2: 4, 3: -1, 4: 6}

    assert ranges_from_starts(starts, slide_count=6, sentence_count=9) == {
        0: [],
        1: [0, 4],
        2: [4, 6],
        3: [],
        4: [6, 9],
        5: [],
    }


def test_starts_out_of_order_or_out_of_range_are_dropped():
    starts = {0: 3, 1: 2, 2: 3, 3: 12, 4: 5, 7: 6}

    assert ranges_from_starts(starts, slide_count=5, sentence_count=10) == {
        0: [3, 5],
        1: [],
        2: [],
        3: [],
        4: [5, 10],
    }


def test_one_part_per_slide_maps_by_position_and_skips_empty_parts():
    script = parse_script("Slide 1: A\nOne. Two.\nSlide 2: B\nSlide 3: C\nThree.")

    assert positional_ranges(script) == {0: [0, 2], 1: [], 2: [2, 3]}


def test_fallback_spreads_parts_over_the_slides_by_position():
    script = parse_script("Slide 1: A\nOne.\nSlide 2: B\nTwo. Three.\nSlide 3: C\nFour.")

    assert proportional_ranges(script, slide_count=5) == {
        0: [0, 1],
        1: [1, 3],
        2: [],
        3: [3, 4],
        4: [],
    }
    assert proportional_ranges(script, slide_count=2) == {0: [0, 1], 1: [1, 4]}
