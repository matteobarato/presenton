"""Narration audio and avatar video belong to a slide row, not to a position.

Adding, removing or replacing a slide anywhere in the deck must keep every other
slide's audio and video attached to it, and every API that reports a position must
report the slide's current one.
"""

import types
import uuid

from _video_http_helpers import _build_client, _rows, _run, _upload
from models.sql.slide import SlideModel
from models.sql.slide_video import SlideVideoModel
from models.sql.speaker_note_audio import SpeakerNoteAudioModel
from services.chat import memory_layer
from services.chat.memory_layer import PresentationChatMemoryLayer
from test_slide_video_endpoint_http import _seed_audio


def _deck(client, presentation_id):
    return client.get(f"/api/v1/ppt/presentation/{presentation_id}").json()["slides"]


def _update(client, presentation_id, slides):
    response = client.patch(
        "/api/v1/ppt/presentation/update",
        json={"id": str(presentation_id), "slides": slides},
    )
    assert response.status_code == 200, response.text
    return response


def _narrated_deck(tmp_path, monkeypatch):
    """Two slides; slide 1 has Italian narration and an avatar video."""
    client, presentation_id, slide_ids, sessions, app_data = _build_client(
        tmp_path, monkeypatch
    )
    _seed_audio(sessions, app_data, presentation_id, slide_ids[1], 1)
    assert _upload(client, presentation_id, 1).status_code == 200
    return client, presentation_id, slide_ids, sessions


def _assert_media_on(client, presentation_id, sessions, slide_id, index):
    audios = _rows(sessions, SpeakerNoteAudioModel)
    videos = _rows(sessions, SlideVideoModel)
    assert [a.slide for a in audios] == [slide_id]
    assert [v.slide for v in videos] == [slide_id]

    by_id = {s["id"]: s for s in _deck(client, presentation_id)}
    assert by_id[str(slide_id)]["index"] == index

    videos_api = client.get(f"/api/v1/ppt/presentation/{presentation_id}/videos").json()
    assert [(v["slide_id"], v["slide_index"]) for v in videos_api["videos"]] == [
        (str(slide_id), index)
    ]

    audio_api = client.get(
        f"/api/v1/ppt/presentation/{presentation_id}/speaker-notes/tts",
        params={"language": "it"},
    ).json()
    assert [(a["slide_id"], a["slide_index"]) for a in audio_api["audios"]] == [
        (str(slide_id), index)
    ]
    one = client.get(
        f"/api/v1/ppt/presentation/{presentation_id}/speaker-notes/tts/{index}",
        params={"language": "it"},
    )
    assert one.status_code == 200, one.text
    assert one.json()["slide_id"] == str(slide_id)


def _new_slide_payload(template, presentation_id, index):
    payload = {
        k: v for k, v in template.items() if k not in {"id", "index", "speaker_note"}
    }
    return {
        **payload,
        "id": str(uuid.uuid4()),
        "presentation": str(presentation_id),
        "index": index,
        "speaker_note": "",
    }


def test_editor_insert_before_keeps_media_on_its_slide(tmp_path, monkeypatch):
    client, presentation_id, slide_ids, sessions = _narrated_deck(tmp_path, monkeypatch)
    slides = _deck(client, presentation_id)

    new = _new_slide_payload(slides[0], presentation_id, 0)
    reordered = [new, *slides]
    for index, slide in enumerate(reordered):
        slide["index"] = index
    _update(client, presentation_id, reordered)

    _assert_media_on(client, presentation_id, sessions, slide_ids[1], 2)


def test_editor_delete_before_keeps_media_on_its_slide(tmp_path, monkeypatch):
    client, presentation_id, slide_ids, sessions = _narrated_deck(tmp_path, monkeypatch)
    slides = _deck(client, presentation_id)

    remaining = [{**slides[1], "index": 0}]
    _update(client, presentation_id, remaining)

    _assert_media_on(client, presentation_id, sessions, slide_ids[1], 0)


def test_editor_delete_drops_only_that_slides_media(tmp_path, monkeypatch):
    client, presentation_id, slide_ids, sessions = _narrated_deck(tmp_path, monkeypatch)
    slides = _deck(client, presentation_id)

    _update(client, presentation_id, [slides[0]])

    assert _rows(sessions, SpeakerNoteAudioModel) == []
    assert _rows(sessions, SlideVideoModel) == []


def _memory(sessions, presentation_id, call):
    async def run(session):
        return await call(PresentationChatMemoryLayer(session, presentation_id))

    return _run(sessions, run)


def test_chat_add_before_keeps_media_on_its_slide(tmp_path, monkeypatch):
    client, presentation_id, slide_ids, sessions = _narrated_deck(tmp_path, monkeypatch)

    result = _memory(sessions, presentation_id, lambda m: m.add_blank_slide(index=0))
    assert result["added"] is True, result

    _assert_media_on(client, presentation_id, sessions, slide_ids[1], 2)


def test_chat_delete_before_keeps_media_on_its_slide(tmp_path, monkeypatch):
    client, presentation_id, slide_ids, sessions = _narrated_deck(tmp_path, monkeypatch)

    result = _memory(sessions, presentation_id, lambda m: m.delete_slide(index=0))
    assert result["deleted"] is True, result

    _assert_media_on(client, presentation_id, sessions, slide_ids[1], 0)


def test_chat_replace_keeps_the_slide_id(tmp_path, monkeypatch):
    """Rewriting a slide in chat edits that slide; its audio and video stay with it."""
    client, presentation_id, slide_ids, sessions = _narrated_deck(tmp_path, monkeypatch)
    slide = _deck(client, presentation_id)[1]

    # Template resolution and asset fetching are not under test here.
    async def layout(self, layout_id, presentation=None):
        return types.SimpleNamespace(id=layout_id, json_schema={})

    async def ui(self, *, presentation, layout_id, content):
        return slide["ui"]

    async def no_assets(**_):
        return []

    async def no_memory(**_):
        return None

    monkeypatch.setattr(PresentationChatMemoryLayer, "_get_layout_by_id", layout)
    monkeypatch.setattr(PresentationChatMemoryLayer, "_build_template_slide_ui", ui)
    monkeypatch.setattr(
        memory_layer, "process_old_and_new_slides_and_fetch_assets", no_assets
    )
    monkeypatch.setattr(
        memory_layer.MEM0_PRESENTATION_MEMORY_SERVICE, "store_slide_edit", no_memory
    )

    result = _memory(
        sessions,
        presentation_id,
        lambda m: m.save_slide(
            content=slide["content"],
            layout_id=slide["layout"],
            index=1,
            replace_old_slide_at_index=True,
        ),
    )
    assert result.get("saved") is True, result

    stored = _rows(sessions, SlideModel)
    assert {s.id for s in stored} == set(slide_ids)
    _assert_media_on(client, presentation_id, sessions, slide_ids[1], 1)
