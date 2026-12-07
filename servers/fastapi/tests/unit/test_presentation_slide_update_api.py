import asyncio
import uuid

import pytest
from fastapi import HTTPException

from api.v1.ppt.endpoints.presentation import update_presentation_slide
from models.sql.slide import SlideModel
from tests.conftest import FakeAsyncSession


def _slide(
    *,
    slide_id: uuid.UUID | None = None,
    presentation_id: uuid.UUID | None = None,
    index: int = 0,
    title: str = "Original",
) -> SlideModel:
    return SlideModel(
        id=slide_id or uuid.uuid4(),
        presentation=presentation_id or uuid.uuid4(),
        layout_group="general",
        layout="title",
        index=index,
        content={"title": title},
        properties={"accent": "blue"},
        ui={"components": []},
    )


def test_slide_update_changes_only_mutable_slide_fields():
    stored = _slide(index=2)
    incoming = _slide(
        slide_id=stored.id,
        presentation_id=stored.presentation,
        index=99,
        title="Updated",
    )
    incoming.layout = "content"
    incoming.speaker_note = "Updated note"
    incoming.properties = {"accent": "green"}
    incoming.ui = {"components": [{"id": "hero"}]}
    session = FakeAsyncSession(get_results={stored.id: stored})

    result = asyncio.run(
        update_presentation_slide(slide=incoming, sql_session=session)
    )

    assert result is stored
    assert stored.content == {"title": "Updated"}
    assert stored.layout == "content"
    assert stored.speaker_note == "Updated note"
    assert stored.properties == {"accent": "green"}
    assert stored.ui == {"components": [{"id": "hero"}]}
    assert stored.index == 2
    assert stored.id == incoming.id
    assert stored.presentation == incoming.presentation
    assert session.added == [stored]
    assert session.commit_count == 1


def test_slide_update_coerces_json_uuid_strings_before_database_lookup():
    stored = _slide()
    incoming = _slide(
        slide_id=stored.id,
        presentation_id=stored.presentation,
        title="Updated",
    )
    # SQLModel table models preserve UUIDs as strings when validated from JSON.
    incoming = SlideModel.model_validate_json(incoming.model_dump_json())
    assert isinstance(incoming.id, str)
    assert isinstance(incoming.presentation, str)
    session = FakeAsyncSession(get_results={stored.id: stored})

    result = asyncio.run(
        update_presentation_slide(slide=incoming, sql_session=session)
    )

    assert result is stored
    assert stored.content == {"title": "Updated"}
    assert session.commit_count == 1


def test_slide_update_rejects_invalid_uuid_strings():
    incoming = _slide()
    incoming.id = "not-a-uuid"
    session = FakeAsyncSession()

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            update_presentation_slide(slide=incoming, sql_session=session)
        )

    assert exc_info.value.status_code == 422
    assert session.commit_count == 0


def test_slide_update_rejects_unknown_slide():
    incoming = _slide()
    session = FakeAsyncSession()

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            update_presentation_slide(slide=incoming, sql_session=session)
        )

    assert exc_info.value.status_code == 404
    assert session.commit_count == 0


def test_slide_update_rejects_presentation_mismatch():
    stored = _slide()
    incoming = _slide(slide_id=stored.id, presentation_id=uuid.uuid4())
    session = FakeAsyncSession(get_results={stored.id: stored})

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            update_presentation_slide(slide=incoming, sql_session=session)
        )

    assert exc_info.value.status_code == 400
    assert session.commit_count == 0


# --- Deck/slide updates must never overwrite a slide's animation plan -------

from datetime import datetime, timezone  # noqa: E402

from api.v1.ppt.endpoints.presentation import update_presentation  # noqa: E402
from models.sql.presentation import PresentationModel, PresentationVersion  # noqa: E402

_USER_PLAN = {"version": 1, "steps": [{"target": "title", "effect": "fade-in"}]}


class _DeckSession(FakeAsyncSession):
    def __init__(self, presentation, stored_slides):
        super().__init__(get_results={presentation.id: presentation})
        self._stored_slides = stored_slides

    async def scalars(self, *_args, **_kwargs):
        return list(self._stored_slides)


def _deck(stored: SlideModel) -> PresentationModel:
    now = datetime.now(timezone.utc)
    return PresentationModel(
        id=stored.presentation,
        version=PresentationVersion.V2_STANDARD,
        content="c",
        n_slides=1,
        language="en",
        created_at=now,
        updated_at=now,
    )


@pytest.mark.parametrize("incoming_animation", [None, {"version": 1, "steps": []}])
def test_deck_update_never_overwrites_stored_animation(incoming_animation):
    stored = _slide(index=0)
    stored.animation = dict(_USER_PLAN)
    incoming = _slide(
        slide_id=stored.id, presentation_id=stored.presentation, index=3, title="New"
    )
    incoming.animation = incoming_animation
    session = _DeckSession(_deck(stored), [stored])

    asyncio.run(
        update_presentation(
            id=stored.presentation, slides=[incoming], sql_session=session
        )
    )

    assert stored.animation == _USER_PLAN
    assert stored.content == {"title": "New"}
    assert stored.index == 3


@pytest.mark.parametrize("incoming_animation", [None, {"version": 1, "steps": []}])
def test_slide_update_never_overwrites_stored_animation(incoming_animation):
    stored = _slide(index=2)
    stored.animation = dict(_USER_PLAN)
    incoming = _slide(
        slide_id=stored.id, presentation_id=stored.presentation, title="New"
    )
    incoming.animation = incoming_animation
    session = FakeAsyncSession(get_results={stored.id: stored})

    asyncio.run(update_presentation_slide(slide=incoming, sql_session=session))

    assert stored.animation == _USER_PLAN
    assert stored.content == {"title": "New"}


def test_regenerate_uses_selected_slides_original_outline(monkeypatch):
    from unittest.mock import AsyncMock
    from api.v1.ppt.endpoints import presentation as endpoint

    slide = _slide(index=0)
    deck = _deck(slide)
    other = _slide(presentation_id=deck.id, index=1)
    slide.properties = {"outline_index": 1}
    deck.outlines = {"slides": [{"content": "Other topic"}, {"content": "Selected topic"}]}
    deck.layout = {"name": "general", "slides": [{"id": slide.layout, "json_schema": {}}]}
    generate = AsyncMock(return_value={"title": "New"})
    monkeypatch.setattr(endpoint, "get_slide_content_from_type_and_outline", generate)
    monkeypatch.setattr(endpoint, "ImageGenerationService", lambda _: None)
    monkeypatch.setattr(endpoint, "get_images_directory", lambda: "")
    session = FakeAsyncSession({deck.id: deck, slide.id: slide, other.id: other})

    result = asyncio.run(endpoint.regenerate_presentation_slide(deck.id, slide.id, session))

    assert result is slide
    assert result.content == {"title": "New"}
    assert generate.await_args.args[1].content == "Selected topic"
    assert generate.await_count == 1
    assert other.content == {"title": "Original"}
    assert session.commit_count == 1


def test_regenerate_refuses_direct_powerpoint_import():
    from api.v1.ppt.endpoints.presentation import regenerate_presentation_slide

    slide = _slide()
    deck = _deck(slide)
    deck.source = "pptx"
    session = FakeAsyncSession({deck.id: deck, slide.id: slide})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(regenerate_presentation_slide(deck.id, slide.id, session))
    assert exc.value.status_code == 409
    assert session.commit_count == 0


def test_regenerate_smart_generates_one_slide(monkeypatch):
    from unittest.mock import AsyncMock
    from api.v1.ppt.endpoints import presentation as endpoint

    slide = _slide(index=1)
    slide.html_content = '<section data-slide-type="toc">Topics covered</section>'
    deck = _deck(slide)
    deck.generation_mode = "smart"
    session = FakeAsyncSession({deck.id: deck, slide.id: slide})
    generate = AsyncMock(return_value={"slides": [{"title": "Topics", "html": "<section>Fresh</section>"}]})
    monkeypatch.setattr(endpoint, "generate_smart_presentation", generate)
    monkeypatch.setattr(endpoint, "load_community_references", AsyncMock(return_value=[]))
    result = asyncio.run(endpoint.regenerate_presentation_slide(deck.id, slide.id, session))
    assert result.html_content == "<section>Fresh</section>"
    assert generate.await_args.kwargs["n_slides"] == 1
    assert generate.await_args.kwargs["include_table_of_contents"]
