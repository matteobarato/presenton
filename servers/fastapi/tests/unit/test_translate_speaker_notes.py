import asyncio
from types import SimpleNamespace

from utils.llm_calls.generate_speaker_notes import SPEAKER_NOTE_LENGTHS, SCRIPT_NOTE_MAX_CHARACTERS
from utils.llm_calls.translate_speaker_notes import translate_speaker_note


def test_the_longest_note_a_deck_can_have_can_be_translated(monkeypatch):
    longest = max(SCRIPT_NOTE_MAX_CHARACTERS, *(limit for *_, limit in SPEAKER_NOTE_LENGTHS.values()))
    schemas = []

    async def fake(_client, _model, **kwargs):
        schemas.append(kwargs["json_schema"])
        return {"translated_note": "Tradotto. " * (longest // 10)}

    module = "utils.llm_calls.translate_speaker_notes"
    monkeypatch.setattr(f"{module}.get_client", lambda **_kwargs: object())
    monkeypatch.setattr(f"{module}.get_llm_config", lambda **_kwargs: SimpleNamespace())
    monkeypatch.setattr(f"{module}.get_model", lambda: "model")
    monkeypatch.setattr(f"{module}.generate_structured_with_schema_retries", fake)

    translated = asyncio.run(
        translate_speaker_note(note="Translated. " * (longest // 12), target_language="Italian")
    )

    assert translated.startswith("Tradotto.")
    assert schemas[0]["properties"]["translated_note"]["maxLength"] >= longest
