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
