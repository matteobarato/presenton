import os
from datetime import datetime
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from enums.async_task_status import AsyncTaskStatus
from models.sql.async_task import AsyncTaskModel
from services.database import get_async_session
from utils.asset_directory_utils import get_exports_directory
from utils.get_env import get_app_data_directory_env
from utils.mcp_public_urls import absolute_mcp_result_links


API_V1_ASYNC_TASKS_ROUTER = APIRouter(
    prefix="/api/v1/async-tasks",
    tags=["Async Tasks"],
)


@API_V1_ASYNC_TASKS_ROUTER.get(
    "",
    response_model=list[AsyncTaskModel],
)
async def list_async_tasks(
    task_type: str | None = Query(default=None, alias="type"),
    status: AsyncTaskStatus | None = Query(default=None),
    created_at: datetime | None = Query(
        default=None,
        description=(
            "Only include tasks created at or after this timestamp. "
            "Alias for created_at_from."
        ),
    ),
    created_at_from: datetime | None = Query(
        default=None,
        description="Only include tasks created at or after this timestamp",
    ),
    created_at_to: datetime | None = Query(
        default=None,
        description="Only include tasks created at or before this timestamp",
    ),
    order_by: Literal["created_at", "updated_at"] = Query(default="created_at"),
    order: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    sql_session: AsyncSession = Depends(get_async_session),
):
    statement = select(AsyncTaskModel)
    if task_type is not None:
        # A combined history can page through several task types in one query.
        statement = statement.where(AsyncTaskModel.type.in_(task_type.split(",")))
    if status is not None:
        statement = statement.where(AsyncTaskModel.status == status)
    created_at_start = created_at_from or created_at
    if created_at_start is not None:
        statement = statement.where(AsyncTaskModel.created_at >= created_at_start)
    if created_at_to is not None:
        statement = statement.where(AsyncTaskModel.created_at <= created_at_to)

    order_column = getattr(AsyncTaskModel, order_by)
    statement = statement.order_by(
        order_column.asc() if order == "asc" else order_column.desc(),
        AsyncTaskModel.id.asc() if order == "asc" else AsyncTaskModel.id.desc(),
    )
    statement = statement.offset(offset).limit(limit)

    result = await sql_session.execute(statement)
    return list(result.scalars().all())


@API_V1_ASYNC_TASKS_ROUTER.get(
    "/status/{id}",
    response_model=AsyncTaskModel,
)
async def check_async_task_status(
    request: Request,
    id: str = Path(description="ID of the async task"),
    sql_session: AsyncSession = Depends(get_async_session),
):
    task = await sql_session.get(AsyncTaskModel, id)
    if not task:
        raise HTTPException(status_code=404, detail="No async task found")
    response = task.model_dump(mode="python")
    if task.data:
        response["data"] = absolute_mcp_result_links(request, task.data)
    return response


# Export history rows the Exports page may remove. MP4 rows are history only: the
# rendered video belongs to the deck (the editor plays it) and is deleted there.
DELETABLE_EXPORT_TASK_TYPES = (
    "presentation.export.pptx",
    "presentation.export.pdf",
    "presentation.video",
)
EXPORT_FILE_TASK_TYPES = DELETABLE_EXPORT_TASK_TYPES[:2]


def _export_file_path(task: AsyncTaskModel) -> str | None:
    """Filesystem path of a completed PPTX/PDF export, or None when it is not ours to delete."""
    raw = (task.data or {}).get("path")
    app_data = get_app_data_directory_env()
    if task.type not in EXPORT_FILE_TASK_TYPES or not isinstance(raw, str) or not app_data:
        return None
    url_path = urlparse(raw).path
    if not url_path.startswith("/app_data/exports/"):
        return None
    candidate = os.path.realpath(
        os.path.join(app_data, url_path[len("/app_data/") :])
    )
    exports_root = os.path.realpath(get_exports_directory())
    if os.path.commonpath([candidate, exports_root]) != exports_root:
        return None
    return candidate if os.path.isfile(candidate) else None


@API_V1_ASYNC_TASKS_ROUTER.delete("/{id}", status_code=204)
async def delete_export_task(
    id: str = Path(description="ID of the export task"),
    sql_session: AsyncSession = Depends(get_async_session),
):
    """Remove one finished export from the history, along with its PPTX/PDF file."""
    task = await sql_session.get(AsyncTaskModel, id)
    if not task:
        raise HTTPException(status_code=404, detail="No async task found")
    if task.type not in DELETABLE_EXPORT_TASK_TYPES:
        raise HTTPException(status_code=400, detail="Only exports can be deleted")
    if task.status == AsyncTaskStatus.PENDING:
        raise HTTPException(status_code=409, detail="The export is still in progress")

    file_path = _export_file_path(task)
    if file_path:
        # A re-export can reuse the same file name; keep the file while another entry still points at it.
        others = await sql_session.execute(
            select(AsyncTaskModel).where(
                AsyncTaskModel.type.in_(EXPORT_FILE_TASK_TYPES),
                AsyncTaskModel.id != task.id,
            )
        )
        shared = any(
            other.id != task.id and _export_file_path(other) == file_path
            for other in others.scalars().all()
        )
        if shared:
            file_path = None

    await sql_session.delete(task)
    await sql_session.commit()
    if file_path:
        try:
            os.remove(file_path)
        except FileNotFoundError:
            pass
