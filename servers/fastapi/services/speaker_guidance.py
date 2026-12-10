from pathlib import Path
from typing import Sequence

from fastapi import HTTPException

from models.speaker_guidance import (
    MAX_GUIDANCE_MATERIAL_CHARACTERS,
    SpeakerGuidanceMaterial,
    SpeakerGuidanceRequest,
    SpeakerGuidanceSummary,
)
from models.sql.presentation import PresentationModel
from models.sql.slide import SlideModel
from services.temp_file_service import TEMP_FILE_SERVICE


def stored_guidance(presentation: PresentationModel) -> dict | None:
    guidance = (presentation.narration or {}).get("guidance")
    return guidance if isinstance(guidance, dict) else None


def guidance_summary(presentation: PresentationModel) -> SpeakerGuidanceSummary | None:
    guidance = stored_guidance(presentation)
    if guidance is None:
        return None
    return SpeakerGuidanceSummary(
        text=guidance["text"],
        material=[
            SpeakerGuidanceMaterial(name=item["name"], characters=len(item["text"]))
            for item in guidance["material"]
        ],
        pending_slide_ids=guidance["pending_slide_ids"],
    )


def public_narration(presentation: PresentationModel) -> dict | None:
    summary = guidance_summary(presentation)
    if summary is None:
        return presentation.narration
    return {**presentation.narration, "guidance": summary.model_dump()}


def load_guidance_material(request: SpeakerGuidanceRequest) -> list[dict[str, str]]:
    paths = TEMP_FILE_SERVICE.resolve_existing_temp_paths(request.file_paths)
    material = []
    remaining = MAX_GUIDANCE_MATERIAL_CHARACTERS
    # Reserve a share for later files so a large first reference cannot hide them.
    for index, value in enumerate(paths):
        path = Path(value)
        if path.suffix.lower() != ".txt" or not path.is_file():
            raise HTTPException(422, "Guidance files must be decomposed text files")
        name = (request.file_names[index] if request.file_names else "") or path.name
        name = TEMP_FILE_SERVICE.sanitize_upload_filename(name)[:255]
        try:
            with path.open(encoding="utf-8-sig", errors="replace") as stream:
                text = stream.read(remaining // (len(paths) - index)).strip()
        except OSError as exc:
            raise HTTPException(422, "Could not read the guidance file") from exc
        if not text:
            raise HTTPException(422, f"No text could be read from {name}")
        material.append({"name": name, "text": text})
        remaining -= len(text)
    return material


def copy_guidance_slide_ids(
    presentation: PresentationModel,
    originals: Sequence[SlideModel],
    copies: Sequence[SlideModel],
) -> None:
    guidance = stored_guidance(presentation)
    if not guidance:
        return
    ids = {str(original.id): str(copy.id) for original, copy in zip(originals, copies)}
    guidance["source_notes"] = {
        ids[key]: note for key, note in guidance["source_notes"].items() if key in ids
    }
    guidance["pending_slide_ids"] = [
        ids[key] for key in guidance["pending_slide_ids"] if key in ids
    ]
    if "script_ranges" in guidance:
        guidance["script_ranges"] = {
            ids[key]: span for key, span in guidance["script_ranges"].items() if key in ids
        }
