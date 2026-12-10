import asyncio
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import api.v1.ppt.endpoints.presentation as presentation_endpoint
from api.v1.ppt.endpoints.presentation import PRESENTATION_ROUTER
from models.sql.presentation import PresentationModel, PresentationVersion
from models.sql.slide import SlideModel
from services.database import get_async_session

SMART_HTML = (
    '<section data-slide-type="content" class="relative h-[720px] w-[1280px] '
    "overflow-hidden\"><h1>Revenue</h1><p>ARR up 34%</p></section>"
)


def _build_client(tmp_path, source=None):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'notes.db'}")
    session_maker = async_sessionmaker(engine, expire_on_commit=False)
    presentation_id = uuid.uuid4()

    async def seed():
        async with engine.begin() as connection:
            await connection.run_sync(PresentationModel.__table__.create)
            await connection.run_sync(SlideModel.__table__.create)
        async with session_maker() as session:
            session.add(
                PresentationModel(
                    id=presentation_id,
                    version=PresentationVersion.V2_STANDARD,
                    content="Annual review",
                    n_slides=2,
                    language="English",
                    title="Annual Review",
                    source=source,
                    layout=None,
                    fonts=None,
                    include_title_slide=True,
                )
            )
            session.add(
                SlideModel(
                    presentation=presentation_id,
                    layout_group="smart-html",
                    layout="smart-html",
                    index=0,
                    content={"title": "Revenue"},
                    html_content=SMART_HTML,
                    speaker_note="",
                )
            )
            session.add(
                SlideModel(
                    presentation=presentation_id,
                    layout_group="general",
                    layout="bulleted-list",
                    index=1,
                    content={"title": "Next steps", "items": ["Hire 8 engineers"]},
                    speaker_note="Existing closing note.",
                )
            )
            await session.commit()

    asyncio.run(seed())

    async def override_session():
        async with session_maker() as session:
            yield session

    app = FastAPI()
    app.include_router(PRESENTATION_ROUTER, prefix="/api/v1/ppt")
    app.dependency_overrides[get_async_session] = override_session
    return TestClient(app), presentation_id


def test_speaker_notes_endpoint_backfills_a_mixed_deck_over_http(tmp_path):
    client, presentation_id = _build_client(tmp_path)
    calls = []

    async def fake_notes(**kwargs):
        calls.append(kwargs)
        return {0: "Open on the revenue trend."}

    with patch.object(
        presentation_endpoint, "generate_speaker_notes", new=fake_notes
    ):
        response = client.post(
            f"/api/v1/ppt/presentation/{presentation_id}/speaker-notes"
        )

    assert response.status_code == 200
    body = response.json()
    assert [slide["speaker_note"] for slide in body["slides"]] == [
        "Open on the revenue trend.",
        "Existing closing note.",
    ]
    # Only the slide without a note is generated, and the note that already
    # exists is handed over as narration context.
    assert calls[0]["indexes"] == [0]
    assert calls[0]["known_notes"] == {1: "Existing closing note."}
    assert calls[0]["slides"][0]["html"] == SMART_HTML
    assert calls[0]["slides"][1]["content"]["items"] == ["Hire 8 engineers"]

    # The note was persisted, so a second call has nothing left to write.
    with patch.object(
        presentation_endpoint,
        "generate_speaker_notes",
        new=fake_notes,
    ):
        again = client.post(
            f"/api/v1/ppt/presentation/{presentation_id}/speaker-notes"
        )
    assert again.status_code == 200
    assert len(calls) == 1


def test_speaker_notes_endpoint_regenerates_selected_slides_over_http(tmp_path):
    client, presentation_id = _build_client(tmp_path)
    calls = []

    async def fake_notes(**kwargs):
        calls.append(kwargs)
        return {1: "Rewritten closing note."}

    with patch.object(
        presentation_endpoint, "generate_speaker_notes", new=fake_notes
    ):
        response = client.post(
            f"/api/v1/ppt/presentation/{presentation_id}/speaker-notes",
            json={"slide_indexes": [1], "regenerate": True},
        )

    assert response.status_code == 200
    assert calls[0]["indexes"] == [1]
    assert [slide["speaker_note"] for slide in response.json()["slides"]] == [
        "",
        "Rewritten closing note.",
    ]


def test_speaker_notes_endpoint_reports_unknown_slides_over_http(tmp_path):
    client, presentation_id = _build_client(tmp_path)
    response = client.post(
        f"/api/v1/ppt/presentation/{presentation_id}/speaker-notes",
        json={"slide_indexes": [4]},
    )
    assert response.status_code == 422
    assert "4" in response.json()["detail"]


def test_speaker_notes_endpoint_reports_a_missing_presentation_over_http(tmp_path):
    client, _ = _build_client(tmp_path)
    response = client.post(
        f"/api/v1/ppt/presentation/{uuid.uuid4()}/speaker-notes"
    )
    assert response.status_code == 404


def test_speaker_notes_put_sets_notes_by_hand_over_http(tmp_path):
    client, presentation_id = _build_client(tmp_path)

    async def fail_notes(**kwargs):
        raise AssertionError("manual notes must not call the LLM")

    with patch.object(
        presentation_endpoint, "generate_speaker_notes", new=fail_notes
    ):
        response = client.put(
            f"/api/v1/ppt/presentation/{presentation_id}/speaker-notes",
            json={
                "notes": [
                    {"slide_index": 0, "speaker_note": "  Hand-written opener.  "}
                ]
            },
        )

    assert response.status_code == 200
    # Only the named slide changes; the other note is left as it was.
    assert [slide["speaker_note"] for slide in response.json()["slides"]] == [
        "Hand-written opener.",
        "Existing closing note.",
    ]

    persisted = client.get(f"/api/v1/ppt/presentation/{presentation_id}")
    assert [slide["speaker_note"] for slide in persisted.json()["slides"]] == [
        "Hand-written opener.",
        "Existing closing note.",
    ]


def test_speaker_notes_put_clears_a_note_over_http(tmp_path):
    client, presentation_id = _build_client(tmp_path)
    response = client.put(
        f"/api/v1/ppt/presentation/{presentation_id}/speaker-notes",
        json={"notes": [{"slide_index": 1, "speaker_note": ""}]},
    )
    assert response.status_code == 200
    assert response.json()["slides"][1]["speaker_note"] == ""


def test_speaker_notes_put_rejects_unknown_and_duplicate_slides_over_http(
    tmp_path,
):
    client, presentation_id = _build_client(tmp_path)
    url = f"/api/v1/ppt/presentation/{presentation_id}/speaker-notes"

    unknown = client.put(
        url, json={"notes": [{"slide_index": 4, "speaker_note": "x"}]}
    )
    assert unknown.status_code == 422
    assert "4" in unknown.json()["detail"]

    duplicate = client.put(
        url,
        json={
            "notes": [
                {"slide_index": 1, "speaker_note": "a"},
                {"slide_index": 1, "speaker_note": "b"},
            ]
        },
    )
    assert duplicate.status_code == 422

    empty = client.put(url, json={"notes": []})
    assert empty.status_code == 422

    # Nothing was written by the rejected requests.
    persisted = client.get(f"/api/v1/ppt/presentation/{presentation_id}")
    assert persisted.json()["slides"][1]["speaker_note"] == "Existing closing note."


def test_speaker_notes_put_reports_a_missing_presentation_over_http(tmp_path):
    client, _ = _build_client(tmp_path)
    response = client.put(
        f"/api/v1/ppt/presentation/{uuid.uuid4()}/speaker-notes",
        json={"notes": [{"slide_index": 0, "speaker_note": "x"}]},
    )
    assert response.status_code == 404


def test_guided_import_uses_original_notes_and_retries_only_unfinished_slides(tmp_path, monkeypatch):
    client, presentation_id = _build_client(tmp_path, source="pptx")
    root = f"/api/v1/ppt/presentation/{presentation_id}"
    guidance_url = f"{root}/narration/guidance"
    monkeypatch.setattr(presentation_endpoint.TEMP_FILE_SERVICE, "base_dir", str(tmp_path))
    source = tmp_path / "briefing.txt"
    source.write_text("Rollout starts in September.", encoding="utf-8")
    request = {
        "text": "Emphasize the schedule.",
        "file_paths": [str(source)],
        "file_names": ["briefing.pdf"],
    }
    assert client.put(guidance_url, json={**request, "file_paths": ["/outside.txt"]}).status_code == 400
    saved = client.put(guidance_url, json=request)
    assert saved.status_code == 200
    assert saved.json()["material"] == [{"name": "briefing.pdf", "characters": 28}]
    assert len(saved.json()["pending_slide_ids"]) == 1
    assert client.get(guidance_url).json() == saved.json()
    assert client.put(guidance_url, json=request).json() == saved.json()
    source.unlink()

    calls = []

    async def fake_notes(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return {0: "Open on the revenue trend."}
        return {1: "The rollout starts in September."}

    monkeypatch.setattr(presentation_endpoint, "generate_speaker_notes", fake_notes)
    first = client.post(f"{root}/speaker-notes").json()
    assert first["speaker_guidance"] == saved.json()
    assert calls[0]["indexes"] == [0, 1]
    assert calls[0]["guidance"].source_notes == {1: "Existing closing note."}
    assert "Rollout starts in September." in calls[0]["guidance"].references_for("Next steps")
    retry = client.post(f"{root}/speaker-notes").json()
    assert retry["speaker_guidance"]["pending_slide_ids"] == []
    assert retry["slides"][1]["speaker_note"] == "The rollout starts in September."
    assert calls[1]["indexes"] == [1]
    assert client.post(f"{root}/speaker-notes").status_code == 200
    assert len(calls) == 2

    copy = client.post(f"{root}/duplicate").json()
    client.post(f"/api/v1/ppt/presentation/{copy['id']}/speaker-notes", json={"regenerate": True})
    assert calls[-1]["guidance"].source_notes == {1: "Existing closing note."}
    assert client.put(guidance_url, json={}).json() is None


def test_a_script_for_an_imported_deck_is_mapped_when_saved_and_kept(tmp_path, monkeypatch):
    client, presentation_id = _build_client(tmp_path, source="pptx")
    root = f"/api/v1/ppt/presentation/{presentation_id}"
    guidance_url = f"{root}/narration/guidance"
    monkeypatch.setattr(presentation_endpoint.TEMP_FILE_SERVICE, "base_dir", str(tmp_path))
    talk = tmp_path / "talk.txt"
    talk.write_text(
        "SLIDE 1: Revenue\nARR grew, ehm, 34%.\nSLIDE 2: Next steps\nWe hire eight engineers.\n",
        encoding="utf-8",
    )
    request = {"text": "", "file_paths": [str(talk)], "file_names": ["talk.txt"]}
    calls, alignments = [], []

    async def fake_notes(**kwargs):
        calls.append(kwargs)
        return {0: f"Spoken {len(calls)}."}

    async def align(deck, script):
        alignments.append(([slide["title"] for slide in deck], len(script.parts)))
        return {0: [0, 2], 1: [2, 3]}

    monkeypatch.setattr(presentation_endpoint, "generate_speaker_notes", fake_notes)
    monkeypatch.setattr(presentation_endpoint, "align_speaker_script", align)

    def script_ranges(presentation_root):
        client.post(f"{presentation_root}/speaker-notes", json={"regenerate": True})
        return calls[-1]["guidance"].script_ranges

    # One part per slide of the PowerPoint: matched by position, no AI call.
    assert client.put(guidance_url, json=request).status_code == 200
    assert script_ranges(root) == {0: [0, 1], 1: [1, 2]}
    assert "script_ranges" not in client.get(root).text

    # New wording keeps the mapping; so does a copy of the deck.
    assert client.put(guidance_url, json={**request, "text": "Slow down."}).status_code == 200
    assert script_ranges(root) == {0: [0, 1], 1: [1, 2]}
    copy = client.post(f"{root}/duplicate").json()
    assert script_ranges(f"/api/v1/ppt/presentation/{copy['id']}") == {0: [0, 1], 1: [1, 2]}
    assert alignments == []

    # A script written for another version of the deck is matched by content when
    # saved, before the wizard adds presenter slides, and only then.
    longer = tmp_path / "longer.txt"
    longer.write_text(
        "Slide 1: Revenue\nARR grew.\nSlide 2: Churn\nChurn fell.\nSlide 3: Next\nWe hire.\n",
        encoding="utf-8",
    )
    assert client.put(
        guidance_url, json={"text": "", "file_paths": [str(longer)], "file_names": ["talk.txt"]}
    ).status_code == 200
    assert alignments == [(["Revenue", "Next steps"], 3)]
    assert script_ranges(root) == {0: [0, 2], 1: [2, 3]}
    assert script_ranges(root) == {0: [0, 2], 1: [2, 3]}
    assert len(alignments) == 1
