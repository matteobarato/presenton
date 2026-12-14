import asyncio
from types import SimpleNamespace

from utils.llm_calls.align_speaker_script import align_speaker_script
from utils.speaker_script import parse_script

SCRIPT = parse_script(
    "SLIDE 1: Why the connector exists\n"
    "Everything stays inside the system. The platform is never opened.\n"
    "SLIDE 2: Terms on both sides\nCourses become editions.\n"
)
SLIDES = [
    {"title": "Connector purpose", "text": "Connector purpose One system"},
    {"title": "Your presenter", "text": "Your presenter"},
    {"title": "Glossary", "text": "Glossary Course = edition"},
]


def _patch(monkeypatch, generate):
    module = "utils.llm_calls.align_speaker_script"
    monkeypatch.setattr(f"{module}.get_client", lambda **_kwargs: object())
    monkeypatch.setattr(f"{module}.get_llm_config", lambda **_kwargs: SimpleNamespace())
    monkeypatch.setattr(f"{module}.get_model", lambda: "model")
    monkeypatch.setattr(f"{module}.generate_structured_with_schema_retries", generate)


def test_each_slide_says_the_sentences_from_its_first_one_to_the_next_slides(monkeypatch):
    prompts = []

    async def fake(_client, _model, **kwargs):
        prompts.append(kwargs["messages"][1].content)
        return {
            "slides": [
                {"slide": 0, "first_sentence": 0},
                {"slide": 1, "first_sentence": -1},
                {"slide": 2, "first_sentence": 2},
                {"slide": 7, "first_sentence": 1},
            ]
        }

    _patch(monkeypatch, fake)

    assert asyncio.run(align_speaker_script(SLIDES, SCRIPT)) == {0: [0, 2], 1: [], 2: [2, 3]}
    assert '"title": "Glossary"' in prompts[0]
    assert "== Part 2: Terms on both sides\n[2] Courses become editions." in prompts[0]


def test_long_sentences_are_shortened_in_the_listing(monkeypatch):
    prompts = []

    async def fake(_client, _model, **kwargs):
        prompts.append(kwargs["messages"][1].content)
        return {"slides": []}

    _patch(monkeypatch, fake)
    script = parse_script("Slide 1: A\n" + "word " * 100 + "end.\nSlide 2: B\nShort.")

    asyncio.run(align_speaker_script(SLIDES, script))

    listed = next(line for line in prompts[0].splitlines() if line.startswith("[0] "))
    assert len(listed) <= 210
    assert listed.endswith("…")


def test_a_failed_call_falls_back_to_spreading_the_parts_by_position(monkeypatch):
    async def fake(_client, _model, **_kwargs):
        raise RuntimeError("model unavailable")

    _patch(monkeypatch, fake)

    assert asyncio.run(align_speaker_script(SLIDES, SCRIPT)) == {0: [0, 2], 1: [2, 3], 2: []}
