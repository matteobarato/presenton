"""Render a narrated video of a finished presentation.

This is the orchestration layer on top of three already-built pieces: the
ffmpeg wrapper (`utils/ffmpeg_utils.py`), the PDF-to-PNG renderer
(`utils/pdf_to_images.py`) and the speaker-note narration service
(`services/speaker_note_tts_service.py`). None of those know about each
other; this module is what turns "a deck with speaker notes" into "one mp4
with narration, timed slides and (optionally) subtitles".

The pipeline, in order: make sure narration audio exists for every slide that
has a note (reusing what is already stored), work out how long each slide
needs to stay on screen from the real length of its audio, check whether a
previous render already matches those inputs exactly (a content-addressed
`source_hash`, not a timestamp), and if not, render the deck to PNG frames,
build subtitle cues from the text that was actually spoken, and hand one
single ffmpeg invocation a concat list of images and a filter graph that pads
every slide's audio to its exact on-screen duration so picture and sound
never drift apart.

A slide with no note and no audio is not an error: it becomes
`min_slide_seconds` of silence and is reported back in `skipped`, the same
shape `generate_speaker_note_audios` already uses.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import json
import logging
import math
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Sequence, Union

import httpx
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from constants.tts_languages import TTSLanguage, resolve_tts_language
from models.sql.presentation import PresentationModel
from models.sql.presentation_video import PresentationVideoModel
from models.sql.slide import SlideModel
from services.slide_video_service import (
    AVATAR_FIT,
    SlideActor,
    avatar_box,
    avatar_border_radius,
    avatar_stale_reason,
    items_above_video_placeholder,
    list_slide_videos,
    resolve_bubble,
    resolve_slide_actors,
)
# Moved to the slide animation service; re-exported for callers and tests.
from services.slide_animation_service import (  # noqa: F401
    LEGACY_PLAN_CACHE_FILENAME,
    AnimatedVideoUnavailableError,
    _fetch_video_composition,
    _validate_stored_tweens,
    plan_status,
    resolve_slide_animations,
)
from services.speaker_note_tts_service import (
    SpeakerNoteAudioGenerationResult,
    generate_speaker_note_audios,
    list_speaker_note_audios,
)
from utils.asset_directory_utils import app_data_file_url, get_videos_directory
from utils.datetime_utils import get_current_utc_datetime
from utils.export_utils import export_presentation, get_next_app_url
from utils.ffmpeg_utils import (
    FFmpegProgress,
    FFmpegRuntimeError,
    MISSING_FFMPEG_MESSAGE,
    ffmpeg_available,
    media_duration_seconds,
    probe_media,
    run_ffmpeg,
)
from utils.get_env import get_temp_directory_env
from utils.hyperframes_composition import (
    AssetResolver,
    composition_asset_hashes,
    freeze_composition_assets,
    resolve_local_asset,
    SLIDE_HEIGHT,
    SLIDE_WIDTH,
    CompositionSlide,
    write_hyperframes_project,
)
from utils.hyperframes_runner import (
    HyperFramesRenderError,
    HyperFramesUnavailableError,
    gsap_script_path,
    hyperframes_available,
    render_hyperframes_project,
)
from utils.llm_calls.generate_slide_animations import (
    SlideTween,
    slide_animation_end_seconds,
)
from utils.pdf_to_images import PdfRenderError, RenderedPage, render_pdf_to_pngs_async
from utils.speaker_indicator import (
    BUBBLE_SCALE,
    SpeakerIndicatorFrames,
    write_speaker_indicator_frames,
)
from utils.video_actors import (
    ActorSegment,
    ActorSpan,
    AvatarMotionClip,
    actor_input_args,
    actor_overlay_filters,
    fit_filter,
    plan_actor_segments,
    scale_box,
    scale_radius,
)
from utils.runtime_limits import log_memory
from utils.video_avatar_layers import (
    OverAvatarLayer,
    over_avatar_filters,
    over_avatar_input_args,
    plan_over_avatar_layers,
)
from utils.video_crossfade import (
    MAX_CROSSFADE_SECONDS,
    plan_half_fades,
    segment_padding,
    slide_frames,
    xfade_chain,
)
from utils.subtitle_utils import Cue, split_into_cues, write_webvtt
from utils.video_files import remove_deck_video_files, remove_file

LOGGER = logging.getLogger(__name__)

# How many slide-video encodes may run at once. ffmpeg's libx264 encode is
# CPU-bound and single-invocation-heavy; letting an unbounded number of large
# decks encode concurrently would starve the web workers serving everything
# else. Read inline (not through utils/get_env.py) rather than adding a
# module-level constant, so a deployment can change it without a restart of
# anything except this process picking up the new env value on the next call.
_DEFAULT_ENCODE_CONCURRENCY = 1

ProgressCallback = Callable[[dict[str, Any]], Union[None, Awaitable[None]]]

_RESOLUTIONS: dict[str, tuple[int, int]] = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "1440p": (2560, 1440),
}
_FPS_CHOICES = (24, 30)
_SUBTITLES_MODES = ("soft", "burned", "none")

# Bump when a slide rendering change requires rebuilding cached videos.
_VIDEO_EXPORT_LAYOUT_VERSION = 3

_MAX_SLIDE_SECONDS = 3600.0

# Captured after a slide's last tween ends, so its final frame (the one held
# for the rest of the narration) is the settled layout, not the last step of
# an ease.
_ANIMATION_SETTLE_SECONDS = 0.3
_DEFAULT_CROSSFADE_SECONDS = 0.5
# How long the avatar and the bubble take to morph into each other, centred on
# the slide change (see `utils/video_actors.py`).
_PRESENTER_MORPH_SECONDS = 0.8
# An avatar is lip-synced to its narration, so lengths further apart than
# this suggest it was made from a different take.
_AVATAR_DURATION_TOLERANCE_SECONDS = 0.5


class PresentationVideoConfigurationError(RuntimeError):
    """Raised when ffmpeg/ffprobe are not available on this machine."""


class PresentationVideoRenderError(RuntimeError):
    """Raised when rendering frames or encoding the video fails."""


class AvatarLayersUnavailableError(RuntimeError):
    """Raised when the slide content over an avatar cannot be rendered apart;
    the avatar is then drawn over the whole slide."""


@dataclass
class VideoRenderOptions:
    resolution: str = "1080p"
    fps: int = 30
    subtitles_mode: str = "soft"
    min_slide_seconds: float = 3.0
    lead_in_seconds: float = 0.4
    lead_out_seconds: float = 0.4
    voice: Optional[str] = None
    generate_missing_audio: bool = True
    # Animate Template-v2 slide elements in with HyperFrames instead of
    # showing every slide as one still frame.
    animate: bool = False
    # Show the looping "speaker is talking" bubble, at the deck's bubble box,
    # on every narrated slide.
    speaker_indicator: bool = True
    # Fade between slides over this long, centred on each slide change and
    # taken from the silent lead-out/lead-in, so narration is never covered.
    # 0 cuts.
    crossfade_seconds: float = _DEFAULT_CROSSFADE_SECONDS
    # Play each slide's avatar video, muted, in its placeholder. Off, those
    # slides get the voice bubble like any other narrated slide.
    avatars: bool = True

    def __post_init__(self) -> None:
        if self.resolution not in _RESOLUTIONS:
            raise ValueError(
                f"Unsupported resolution {self.resolution!r}; expected one of "
                f"{sorted(_RESOLUTIONS)}"
            )
        if self.fps not in _FPS_CHOICES:
            raise ValueError(
                f"Unsupported fps {self.fps!r}; expected one of {_FPS_CHOICES}"
            )
        if self.subtitles_mode not in _SUBTITLES_MODES:
            raise ValueError(
                f"Unsupported subtitles_mode {self.subtitles_mode!r}; expected "
                f"one of {_SUBTITLES_MODES}"
            )
        if not (0 < self.min_slide_seconds <= _MAX_SLIDE_SECONDS):
            raise ValueError("min_slide_seconds must be a small positive number")
        if not (0 <= self.lead_in_seconds <= _MAX_SLIDE_SECONDS):
            raise ValueError("lead_in_seconds must not be negative")
        if not (0 <= self.lead_out_seconds <= _MAX_SLIDE_SECONDS):
            raise ValueError("lead_out_seconds must not be negative")
        if not (0 <= self.crossfade_seconds <= MAX_CROSSFADE_SECONDS):
            raise ValueError(
                f"crossfade_seconds must be between 0 and {MAX_CROSSFADE_SECONDS:g}"
            )

    @property
    def width(self) -> int:
        return _RESOLUTIONS[self.resolution][0]

    @property
    def height(self) -> int:
        return _RESOLUTIONS[self.resolution][1]

    @property
    def preset(self) -> str:
        preset = f"{self.resolution}-{self.fps}-{self.subtitles_mode}"
        if self.animate:
            preset += "-anim"
        if not self.speaker_indicator:
            preset += "-plain"
        if not self.avatars:
            preset += "-noavatar"
        if self.crossfade_seconds == 0:
            preset += "-cut"
        elif self.crossfade_seconds != _DEFAULT_CROSSFADE_SECONDS:
            preset += f"-xf{round(self.crossfade_seconds * 1000)}"
        return preset


@dataclass
class SlideTiming:
    slide_index: int
    page_index: int
    audio_path: Optional[str]
    text: str
    audio_seconds: float
    start_seconds: float
    duration_seconds: float
    # Not part of the spec'd public shape, but carried along so
    # `compute_video_source_hash` doesn't need a second pass over the slides
    # and audio rows to look these back up.
    slide_id: Optional[uuid.UUID] = None
    audio_id: Optional[uuid.UUID] = None
    source_note_hash: str = ""
    audio_updated_at: Optional[datetime] = None
    # "video", "voice" or "none". Left None it follows the audio (voice when
    # there is any), for timings built without a resolved presenter.
    actor: Optional[str] = None
    avatar_id: Optional[uuid.UUID] = None
    avatar_updated_at: Optional[datetime] = None
    avatar_path: Optional[str] = None
    # The placeholder in stage pixels: (x, y, width, height).
    avatar_box: Optional[tuple[float, float, float, float]] = None
    avatar_fit: str = "fill"
    # The placeholder's corner radius in stage pixels.
    avatar_radius: float = 0.0
    # How many of the slide's top-level items are layered over the avatar.
    avatar_layers_above: int = 0
    avatar_animation_tweens: Optional[list[dict[str, Any]]] = None


@dataclass
class PresentationVideoResult:
    video: PresentationVideoModel
    reused: bool
    skipped: list[dict[str, Any]] = field(default_factory=list)
    narration: Optional[dict[str, Any]] = None
    animation: Optional[dict[str, Any]] = None
    avatars: Optional[dict[str, Any]] = None
    preview: Optional[dict[str, Any]] = None


async def _emit_progress(
    on_progress: Optional[ProgressCallback],
    phase: str,
    completed: float,
    total: float,
) -> None:
    """Call a caller's progress hook, sync or async, without ever raising.

    Mirrors `_invoke_progress_callback` in ffmpeg_utils: a caller's callback
    (updating a DB row, pushing a websocket message, ...) is a side effect
    that must never be allowed to take down the render itself.
    """
    if on_progress is None:
        return
    try:
        result = on_progress({"phase": phase, "completed": completed, "total": total})
        if inspect.isawaitable(result):
            await result
    except Exception:
        LOGGER.warning("presentation video on_progress callback raised", exc_info=True)


_encode_semaphore: Optional[asyncio.Semaphore] = None
_encode_semaphore_size: Optional[int] = None


def _get_encode_semaphore() -> asyncio.Semaphore:
    global _encode_semaphore, _encode_semaphore_size
    raw = os.getenv("PRESENTATION_VIDEO_ENCODE_CONCURRENCY")
    try:
        size = max(1, int(raw)) if raw else _DEFAULT_ENCODE_CONCURRENCY
    except ValueError:
        size = _DEFAULT_ENCODE_CONCURRENCY
    if _encode_semaphore is None or _encode_semaphore_size != size:
        _encode_semaphore = asyncio.Semaphore(size)
        _encode_semaphore_size = size
    return _encode_semaphore


def compute_video_source_hash(
    *,
    timings: Sequence[SlideTiming],
    language_code: str,
    options: VideoRenderOptions,
    bubble_box: Optional[tuple[float, float, float, float]] = None,
    visual_hash: str = "",
    media_hashes: Optional[dict[str, str]] = None,
) -> str:
    """A stable freshness key for a render: same inputs, same hash, always.

    Built from an explicitly ordered, newline-joined string rather than
    hashing a dict or a Python tuple, so the result is stable across
    processes and Python versions (no `hash()`, no dict iteration order).
    """
    hasher = hashlib.sha256()
    lines = [f"export_layout={_VIDEO_EXPORT_LAYOUT_VERSION}", f"visual={visual_hash}"]
    for timing in timings:
        lines.append(
            "slide|"
            + "|".join(
                (
                    str(timing.slide_id),
                    str(timing.slide_index),
                    str(timing.audio_id),
                    hashlib.sha256(timing.text.encode()).hexdigest(),
                    repr(timing.audio_seconds),
                    repr(timing.duration_seconds),
                    timing.source_note_hash or "",
                    (media_hashes or {}).get(timing.audio_path, ""),
                    (media_hashes or {}).get(timing.avatar_path, ""),
                    timing.audio_updated_at.isoformat()
                    if timing.audio_updated_at
                    else "",
                )
            )
        )
        if _slide_actor(timing) == "video":
            lines.append(
                "avatar|"
                + "|".join(
                    (
                        str(timing.avatar_id),
                        timing.avatar_updated_at.isoformat()
                        if timing.avatar_updated_at
                        else "",
                        repr(timing.avatar_box),
                        timing.avatar_fit,
                        repr(timing.avatar_radius),
                    )
                )
                # Only when something is drawn over the avatar, so a render
                # made before avatars could be layered stays valid.
                + (
                    f"|above={timing.avatar_layers_above}"
                    if timing.avatar_layers_above
                    else ""
                )
            )
    if bubble_box is not None:
        # The scale and the morph are part of the key: a render made before
        # the bubble was halved, or before the avatar morphed into it, must
        # be redone.
        lines.append(f"bubble={bubble_box!r}@{BUBBLE_SCALE}+morph")
    lines.append(f"language={language_code}")
    lines.append(f"preset={options.preset}")
    lines.append(f"resolution={options.resolution}")
    lines.append(f"fps={options.fps}")
    lines.append(f"subtitles_mode={options.subtitles_mode}")
    lines.append(f"min_slide_seconds={options.min_slide_seconds!r}")
    lines.append(f"lead_in_seconds={options.lead_in_seconds!r}")
    lines.append(f"lead_out_seconds={options.lead_out_seconds!r}")
    if options.animate:
        lines.append("animate=1")
        for timing in timings:
            if _slide_actor(timing) == "video" and timing.avatar_animation_tweens:
                # The Motion plan can change without changing the avatar file.
                plan = json.dumps(timing.avatar_animation_tweens, sort_keys=True, separators=(",", ":"))
                lines.append(f"avatar-motion:{timing.slide_index}={plan}")
    if options.speaker_indicator:
        lines.append("speaker_indicator=1")
    lines.append(f"crossfade_seconds={options.crossfade_seconds!r}")
    hasher.update("\n".join(lines).encode("utf-8"))
    return hasher.hexdigest()


async def _load_existing_videos(
    sql_session: AsyncSession,
    *,
    presentation_id: uuid.UUID,
    language_code: Optional[str] = None,
) -> list[PresentationVideoModel]:
    statement = select(PresentationVideoModel).where(
        PresentationVideoModel.presentation == presentation_id
    )
    if language_code is not None:
        statement = statement.where(PresentationVideoModel.language == language_code)
    return list(
        await sql_session.scalars(
            statement.order_by(
                PresentationVideoModel.language, PresentationVideoModel.preset
            )
        )
    )


async def list_presentation_videos(
    sql_session: AsyncSession,
    *,
    presentation_id: uuid.UUID,
    language: Optional[str] = None,
) -> list[PresentationVideoModel]:
    """Every rendered video of a deck, across languages and presets."""
    language_code = resolve_tts_language(language).code if language else None
    return await _load_existing_videos(
        sql_session, presentation_id=presentation_id, language_code=language_code
    )


async def delete_presentation_videos(
    sql_session: AsyncSession,
    *,
    presentation_id: uuid.UUID,
    language: Optional[str] = None,
) -> int:
    """Drop stored videos and the files behind them (video + sidecar subtitle)."""
    language_code = resolve_tts_language(language).code if language else None
    videos = await _load_existing_videos(
        sql_session, presentation_id=presentation_id, language_code=language_code
    )
    paths: list[str] = []
    for video in videos:
        if video.path:
            paths.append(video.path)
        if video.subtitle_path:
            paths.append(video.subtitle_path)
        await sql_session.delete(video)
    if videos:
        await sql_session.commit()
    remove_deck_video_files(presentation_id, paths)
    return len(videos)


async def presentation_video_paths(
    sql_session: AsyncSession, *, presentation_id: uuid.UUID
) -> list[str]:
    """Files holding a deck's rendered videos, for a caller about to delete the deck."""
    videos = await _load_existing_videos(
        sql_session, presentation_id=presentation_id
    )
    paths: list[str] = []
    for video in videos:
        if video.path:
            paths.append(video.path)
        if video.subtitle_path:
            paths.append(video.subtitle_path)
    directory = Path(get_videos_directory()) / str(presentation_id)
    paths.extend(str(path) for path in directory.glob("preview-*") if path.is_file())
    cache_path = _animation_cache_path(presentation_id)
    if os.path.isfile(cache_path):
        paths.append(cache_path)
    return paths


def _escape_filtergraph_path(path: str) -> str:
    """Escape a filesystem path for use inside a single-quoted filter value.

    ffmpeg's filtergraph parser treats `:` as an option separator and `'` /
    `\\` as quoting characters, and a temp directory path routinely contains
    `:` on some platforms and always can contain characters the parser would
    otherwise choke on. Wrapping the whole value in single quotes and
    escaping only backslash and single-quote (the two characters special
    *inside* a quoted value) sidesteps having to individually escape `:`.
    """
    return path.replace("\\", "\\\\").replace("'", "\\'").replace(":", "\\:")


def _write_concat_file(
    pages: Sequence[Any], timings: Sequence[SlideTiming], path: str
) -> None:
    """Write the ffmpeg concat-demuxer list for the slide images.

    The final image is repeated once *without* a duration line: the concat
    demuxer ignores the duration on the very last listed file, so without
    this repeat the last slide would flash by for a single frame instead of
    holding for its computed duration. This is a documented ffmpeg quirk, not
    a bug in this code.
    """
    lines: list[str] = []
    for page, timing in zip(pages, timings):
        safe_path = page.path.replace("'", "'\\''")
        lines.append(f"file '{safe_path}'")
        lines.append(f"duration {timing.duration_seconds:.3f}")
    if pages:
        safe_path = pages[-1].path.replace("'", "'\\''")
        lines.append(f"file '{safe_path}'")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def _audio_input_args(timing: SlideTiming) -> list[str]:
    if timing.audio_path:
        return ["-i", timing.audio_path]
    return [
        "-f",
        "lavfi",
        "-t",
        f"{timing.duration_seconds:.3f}",
        "-i",
        "anullsrc=r=44100:cl=stereo",
    ]


def build_ffmpeg_args(
    *,
    concat_path: str,
    image_paths: Sequence[str],
    timings: Sequence[SlideTiming],
    vtt_path: Optional[str],
    options: VideoRenderOptions,
    language_code: str,
    output_path: str,
    speaker_indicator: Optional[SpeakerIndicatorFrames] = None,
    over_avatar_paths: Optional[dict[int, str]] = None,
) -> list[str]:
    """Build the single ffmpeg invocation that assembles the whole video.

    `over_avatar_paths` maps a slide's position to the transparent PNG of the
    content layered over its avatar; that slide's `image_paths` entry is then
    the picture under the avatar.

    Pure and side-effect free (aside from reading `timings`/`options`, which
    are already in memory) so it can be unit tested by inspecting the
    resulting argv without ever spawning ffmpeg.
    """
    burned_subtitles = options.subtitles_mode == "burned" and vtt_path is not None
    crossfade = options.crossfade_seconds > 0 and len(timings) > 1
    spans = slide_frames(
        [(timing.start_seconds, timing.duration_seconds) for timing in timings],
        options.fps,
    )
    half_fades = (
        plan_half_fades([frames for _, frames in spans], options.crossfade_seconds, options.fps)
        if crossfade
        else []
    )

    if burned_subtitles or crossfade:
        # A crossfade needs every slide as its own stream, padded with copies
        # of its edge frames (see `utils/video_crossfade.py`), so it takes this
        # per-slide path too, with one frame per slide held in the graph.
        # Without a crossfade, burning captions means every output frame is drawn on individually,
        # so each one needs its own buffer -- and a still image expanded by
        # the `fps` filter arrives in one unstoppable burst of thousands of
        # frames, which is how this used to exhaust the machine's memory.
        # Looping each slide image at the output frame rate instead makes the
        # demuxer emit one packet per frame, so the input queue applies back
        # pressure and only a handful of frames are ever in flight.
        args: list[str] = []
        for image_path, timing in zip(image_paths, timings):
            if crossfade:
                # A single frame, held by `tpad` in the graph. A looping input
                # per slide would decode frames ahead into its queue until its
                # slide comes up, so memory grew with every slide in the deck.
                args.extend(["-framerate", str(options.fps), "-i", image_path])
                continue
            args.extend(
                [
                    "-loop",
                    "1",
                    "-framerate",
                    str(options.fps),
                    "-t",
                    f"{timing.duration_seconds:.3f}",
                    "-i",
                    image_path,
                ]
            )
        audio_input_start = len(timings)
    else:
        args = ["-f", "concat", "-safe", "0", "-i", concat_path]
        audio_input_start = 1

    for timing in timings:
        args.extend(_audio_input_args(timing))

    soft_subtitles = options.subtitles_mode == "soft" and vtt_path is not None
    subtitle_input_index: Optional[int] = None
    if soft_subtitles:
        subtitle_input_index = audio_input_start + len(timings)
        args.extend(["-i", vtt_path])
    actor_segments = _actor_segments(timings, options, speaker_indicator)
    actor_input_index = _add_actor_inputs(
        args, actor_segments, speaker_indicator, options
    )
    over_layers = plan_over_avatar_layers(spans, half_fades, over_avatar_paths or {})
    over_input_index = _add_over_avatar_inputs(args, over_layers, options.fps)

    filter_parts: list[str] = []
    # The concat demuxer's still-image frames carry timestamps derived from
    # each entry's `duration`, not a fixed frame rate; letting the plain `-r`
    # output option retime them is unreliable (verified against a real
    # ffmpeg encode -- it drifts by seconds on multi-slide input) because it
    # only relabels the stream instead of resampling it. Running the video
    # through an explicit `fps` filter forces a real, correctly-timed
    # constant frame rate, so it is applied unconditionally rather than only
    # when subtitles are burned in.
    # `format` runs *before* `fps`, and that order is a memory fix, not a
    # style choice. The slide images decode to rgb24; the encoder wants
    # yuv420p. With the conversion left implicit it is auto-inserted after
    # `fps`, so every one of the thousands of duplicated still frames is
    # converted -- and allocated -- separately, and a whole deck's worth of
    # 1080p frames piles up in the graph (verified: ~3 MB per frame, 10 GB
    # resident on a five-slide deck, killed by the OOM killer). Converting
    # once up front means `fps` duplicates references to a single buffer.
    if crossfade:
        labels: list[str] = []
        for index, (_, frames) in enumerate(spans):
            before, after = segment_padding(index, half_fades)
            # Converted once, then every held frame references that buffer;
            # `trim` pins the exact length, and timestamps are rebuilt only
            # after `tpad` (see `build_animated_ffmpeg_args`).
            pads: list[str] = []
            if before:
                pads.append(f"start={before}:start_mode=clone")
            if frames + after - 1:
                pads.append(f"stop={frames + after - 1}:stop_mode=clone")
            chain = f"[{index}:v]format=yuv420p,trim=end_frame=1"
            if pads:
                chain += ",tpad=" + ":".join(pads)
            filter_parts.append(
                f"{chain},trim=end_frame={frames + before + after},"
                f"settb=1/{options.fps},setpts=N,fps=fps={options.fps}[s{index}]"
            )
            labels.append(f"s{index}")
        filter_parts.extend(
            xfade_chain(
                labels,
                [start for start, _ in spans[1:]],
                half_fades,
                options.fps,
                "vxf",
            )
        )
        video_chain = f"[vxf]fps=fps={options.fps}"
    elif burned_subtitles:
        slide_labels = "".join(f"[{i}:v]" for i in range(len(timings)))
        video_chain = (
            f"{slide_labels}concat=n={len(timings)}:v=1:a=0,format=yuv420p"
        )
    else:
        video_chain = f"[0:v]format=yuv420p,fps=fps={options.fps}"
    filter_parts.extend(
        _video_output_parts(
            video_chain,
            subtitles_vtt=vtt_path if burned_subtitles else None,
            actor_segments=actor_segments,
            actor_input_index=actor_input_index,
            speaker_indicator=speaker_indicator,
            fps=options.fps,
            over_layers=over_layers,
            over_input_index=over_input_index,
        )
    )
    video_map = "[vout]"

    filter_parts.extend(_audio_filter_parts(timings, options, audio_input_start))

    args.extend(_filter_complex_args(filter_parts))
    args.extend(["-map", video_map, "-map", "[aout]"])
    if soft_subtitles and subtitle_input_index is not None:
        args.extend(["-map", f"{subtitle_input_index}:s:0"])

    # The concat list repeats the final image with no duration, which leaves
    # the demuxer holding it open past the deck's end (see
    # `_write_concat_file`). Capping the output at the timeline's own length
    # stops the video running one slide-duration longer than the narration.
    args.extend(
        _encode_args(
            timings=timings,
            soft_subtitles=soft_subtitles,
            language_code=language_code,
            output_path=output_path,
        )
    )
    return args


def _slide_actor(timing: SlideTiming) -> str:
    if timing.actor is not None:
        return timing.actor
    return "voice" if timing.audio_path else "none"


def _presenter_morph_frames(options: VideoRenderOptions) -> int:
    return min(
        round(_PRESENTER_MORPH_SECONDS * options.fps / 2),
        round(options.lead_in_seconds * options.fps),
        round(options.lead_out_seconds * options.fps),
    )



def _actor_segments(
    timings: Sequence[SlideTiming],
    options: VideoRenderOptions,
    speaker_indicator: Optional[SpeakerIndicatorFrames],
    avatar_motion: Optional[dict[int, AvatarMotionClip]] = None,
) -> list[ActorSegment]:
    """The presenter's overlays: every avatar, and the bubble when it is drawn."""
    frames = slide_frames(
        [(timing.start_seconds, timing.duration_seconds) for timing in timings],
        options.fps,
    )
    lead_in_frames = round(options.lead_in_seconds * options.fps)
    spans: list[ActorSpan] = []
    for position, (timing, (start, count)) in enumerate(zip(timings, frames)):
        actor = _slide_actor(timing)
        if actor == "video" and timing.avatar_path and timing.avatar_box:
            box = scale_box(timing.avatar_box, options.width, options.height)
            spans.append(
                ActorSpan(
                    "video",
                    start,
                    count,
                    avatar_path=timing.avatar_path,
                    box=box,
                    fit=timing.avatar_fit,
                    lead_in_frames=lead_in_frames,
                    radius=scale_radius(timing.avatar_radius, box, options.width),
                    motion=(avatar_motion or {}).get(position),
                )
            )
        elif actor == "voice" and speaker_indicator is not None:
            spans.append(ActorSpan("voice", start, count))
        else:
            spans.append(ActorSpan("none", start, count))
    slide_counts = [count for _, count in frames]
    half_fades = plan_half_fades(slide_counts, options.crossfade_seconds, options.fps)
    # The avatar/bubble morph reaches into the narration's silent lead-out and
    # lead-in only, so no spoken word is covered by it.
    morph_half = _presenter_morph_frames(options)
    morph_halves = [
        max(0, min(morph_half, before // 2, after // 2))
        for before, after in zip(slide_counts, slide_counts[1:])
    ]
    return plan_actor_segments(spans, half_fades, speaker_indicator, morph_halves)


def _add_actor_inputs(
    args: list[str],
    segments: Sequence[ActorSegment],
    speaker_indicator: Optional[SpeakerIndicatorFrames],
    options: VideoRenderOptions,
) -> Optional[int]:
    """Append one input per presenter overlay; the first one's index, if any."""
    if not segments:
        return None
    index = sum(1 for arg in args if arg == "-i")
    args.extend(actor_input_args(segments, speaker_indicator, options.fps))
    return index


def _video_output_parts(
    video_chain: str,
    *,
    subtitles_vtt: Optional[str],
    actor_segments: Sequence[ActorSegment],
    actor_input_index: Optional[int],
    speaker_indicator: Optional[SpeakerIndicatorFrames],
    fps: int,
    over_layers: Sequence[OverAvatarLayer] = (),
    over_input_index: Optional[int] = None,
) -> list[str]:
    """Finish the picture as `[vout]`: the presenter first, then the slide
    content layered over avatars, burned captions on top."""
    subtitles = (
        f"subtitles='{_escape_filtergraph_path(subtitles_vtt)}'"
        if subtitles_vtt is not None
        else None
    )
    has_actors = bool(actor_segments) and actor_input_index is not None
    has_layers = bool(over_layers) and over_input_index is not None
    if not has_actors and not has_layers:
        return [video_chain + (f",{subtitles}" if subtitles else "") + "[vout]"]
    parts = [video_chain + "[vbase]"]
    current = "vbase"
    if has_actors:
        assert actor_input_index is not None
        output = "vact" if subtitles or has_layers else "vout"
        parts.extend(
            actor_overlay_filters(
                actor_segments,
                first_input_index=actor_input_index,
                indicator=speaker_indicator,
                fps=fps,
                video_label=current,
                output_label=output,
            )
        )
        current = output
    if has_layers:
        assert over_input_index is not None
        output = "vlay" if subtitles else "vout"
        parts.extend(
            over_avatar_filters(
                over_layers,
                first_input_index=over_input_index,
                fps=fps,
                video_label=current,
                output_label=output,
            )
        )
        current = output
    if subtitles:
        parts.append(f"[{current}]{subtitles}[vout]")
    return parts


def _add_over_avatar_inputs(
    args: list[str], layers: Sequence[OverAvatarLayer], fps: int
) -> Optional[int]:
    """Append one input per layer over an avatar; the first one's index, if any."""
    if not layers:
        return None
    index = sum(1 for arg in args if arg == "-i")
    args.extend(over_avatar_input_args(layers, fps))
    return index


def _audio_filter_parts(
    timings: Sequence[SlideTiming],
    options: VideoRenderOptions,
    audio_input_start: int,
) -> list[str]:
    """Pad every slide's narration to its exact on-screen time, then join them."""
    filter_parts: list[str] = []
    labels: list[str] = []
    for i, timing in enumerate(timings):
        input_index = audio_input_start + i
        label = f"a{i}"
        labels.append(f"[{label}]")
        if timing.audio_path:
            lead_in_ms = round(options.lead_in_seconds * 1000)
            filter_parts.append(
                f"[{input_index}:a]adelay={lead_in_ms}|{lead_in_ms},apad,"
                f"atrim=0:{timing.duration_seconds:.3f},asetpts=N/SR/TB,"
                f"aformat=sample_rates=44100:channel_layouts=stereo[{label}]"
            )
        else:
            filter_parts.append(
                f"[{input_index}:a]aformat=sample_rates=44100:"
                f"channel_layouts=stereo[{label}]"
            )
    filter_parts.append(
        "".join(labels) + f"concat=n={len(timings)}:v=0:a=1[aout]"
    )
    return filter_parts


def _filter_complex_args(filter_parts: Sequence[str]) -> list[str]:
    """The filter graph, run on a single thread.

    Memory, not speed, is what limits a long export. Every format conversion
    in the graph (one per slide, plus the overlays') gets its own swscale
    context, and with the graph's default of one thread per core each context
    keeps a set of full-frame buffers per thread -- about 56 MB per slide at
    1080p on ffmpeg 7.1, so a 5-minute deck held gigabytes. One thread keeps
    one set per conversion; the output is bit-identical (verified with
    framemd5), the encode only slower (about a third, measured). libx264 keeps
    its own threads.
    """
    return ["-filter_complex_threads", "1", "-filter_complex", ";".join(filter_parts)]


def _encode_args(
    *,
    timings: Sequence[SlideTiming],
    soft_subtitles: bool,
    language_code: str,
    output_path: str,
) -> list[str]:
    args = [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
    ]
    if soft_subtitles:
        args.extend(
            ["-c:s", "mov_text", "-metadata:s:s:0", f"language={language_code}"]
        )
    total_seconds = timings[-1].start_seconds + timings[-1].duration_seconds
    args.extend(["-t", f"{total_seconds:.3f}"])
    args.extend(["-movflags", "+faststart", output_path])
    return args


def trim_video_encode_args(args: list[str], start: float, end: float) -> None:
    """Trim the encoded output after transitions, overlays and captions."""
    limit = len(args) - 1 - args[::-1].index("-t")
    args[limit:limit + 2] = ["-ss", f"{start:.7f}", "-t", f"{end - start:.7f}"]


@dataclass
class AnimatedSegment:
    """One slide's share of the animated clip and of the final video, in frames.

    `clip_frames` is how much of the HyperFrames clip the slide occupies (its
    entrance, or a single frame for a still slide); for the remaining
    `frames - clip_frames` ffmpeg holds its last clip frame.
    """

    slide_index: int
    output_start_frame: int
    frames: int
    clip_start_frame: int
    clip_frames: int

    @property
    def hold_frames(self) -> int:
        return max(0, self.frames - self.clip_frames)


def plan_animated_segments(
    timings: Sequence[SlideTiming],
    entrance_seconds: Sequence[Optional[float]],
    fps: int,
) -> list[AnimatedSegment]:
    """Lay every slide out on a frame grid, for the clip and for the video.

    Frame boundaries come from rounding each slide's *cumulative* start, not
    its own duration, so rounding never accumulates into picture drifting
    away from the narration over a long deck. `entrance_seconds` is None for
    a slide shown as a still, which needs a single clip frame.
    """
    segments: list[AnimatedSegment] = []
    clip_start = 0
    for timing, entrance in zip(timings, entrance_seconds):
        start_frame = round(timing.start_seconds * fps)
        end_frame = round((timing.start_seconds + timing.duration_seconds) * fps)
        frames = max(1, end_frame - start_frame)
        if entrance is None:
            clip_frames = 1
        else:
            wanted = math.ceil(
                (entrance + _ANIMATION_SETTLE_SECONDS) * fps - 1e-9
            )
            clip_frames = max(1, min(frames, wanted))
        segments.append(
            AnimatedSegment(
                slide_index=timing.slide_index,
                output_start_frame=start_frame,
                frames=frames,
                clip_start_frame=clip_start,
                clip_frames=clip_frames,
            )
        )
        clip_start += clip_frames
    return segments


def build_animated_ffmpeg_args(
    *,
    clip_path: str,
    segments: Sequence[AnimatedSegment],
    timings: Sequence[SlideTiming],
    vtt_path: Optional[str],
    options: VideoRenderOptions,
    language_code: str,
    output_path: str,
    speaker_indicator: Optional[SpeakerIndicatorFrames] = None,
    over_avatar_clip: Optional[str] = None,
    over_avatar_slots: Optional[dict[int, tuple[int, int]]] = None,
    avatar_motion: Optional[dict[int, AvatarMotionClip]] = None,
) -> list[str]:
    """Build the ffmpeg invocation that turns the entrance clip into the video.

    `over_avatar_clip` is the alpha clip of the content layered over avatars,
    and `over_avatar_slots` maps a slide's position to its `(clip_start_frame,
    clip_frames)` in it; that slide's stretch of `clip_path` is then the
    picture under the avatar.

    The clip holds every slide's entrance back to back. Each slide reads its
    own stretch of it as a separate input, seeked half a frame before its
    first frame so the seek lands on that frame whatever way the boundary
    rounds, and cut to an exact frame count with `trim`. `tpad` then holds
    the last frame for the rest of the slide's narration, keeping a single
    frame in memory however long the hold is. Splitting one clip input per
    slide would instead buffer every slide's frames until the concat reached
    them, and the `loop` filter that could hold a frame mid-stream counts its
    start frame differently between ffmpeg releases.

    Nothing may retime the frames between the cut and `tpad`: on ffmpeg 7.x
    a `setpts` there leaves `tpad` padding nothing (verified: 36 frames out
    where 120 were asked for, on 7.1, while 6.1 pads correctly), which turns
    every hold into a cut and leaves the video a fraction of its narration's
    length. Timestamps are rebuilt from the frame count after the concat
    instead, which also pins the output to an exact constant frame rate.

    With a crossfade the same `tpad` also adds the edge copies each fade
    needs, timestamps are rebuilt per segment right after it, and the
    segments are joined with centred `xfade`s instead of `concat` (see
    `utils/video_crossfade.py`).
    """
    args: list[str] = []
    for segment in segments:
        seek = max(0.0, (segment.clip_start_frame - 0.5) / options.fps)
        # One decoder thread: every slide is its own 1080p decoder, and a
        # thread per core would hold frames per thread for each of them.
        args.extend(
            [
                "-threads",
                "1",
                "-ss",
                f"{seek:.6f}",
                "-t",
                f"{(segment.clip_frames + 1) / options.fps:.6f}",
                "-i",
                clip_path,
            ]
        )
    audio_input_start = len(segments)
    for timing in timings:
        args.extend(_audio_input_args(timing))

    soft_subtitles = options.subtitles_mode == "soft" and vtt_path is not None
    subtitle_input_index: Optional[int] = None
    if soft_subtitles:
        subtitle_input_index = audio_input_start + len(timings)
        args.extend(["-i", vtt_path])
    actor_segments = _actor_segments(timings, options, speaker_indicator, avatar_motion)
    actor_input_index = _add_actor_inputs(
        args, actor_segments, speaker_indicator, options
    )

    filter_parts: list[str] = []
    labels: list[str] = []
    crossfade = options.crossfade_seconds > 0 and len(segments) > 1
    half_fades = (
        plan_half_fades(
            [segment.frames for segment in segments],
            options.crossfade_seconds,
            options.fps,
        )
        if crossfade
        else []
    )
    slots = over_avatar_slots if over_avatar_clip else None
    over_layers = plan_over_avatar_layers(
        [(segment.output_start_frame, segment.frames) for segment in segments],
        half_fades,
        {position: over_avatar_clip for position in slots or {}},
        clip_slots=slots,
    )
    over_input_index = _add_over_avatar_inputs(args, over_layers, options.fps)
    for index, segment in enumerate(segments):
        chain = f"[{index}:v]trim=end_frame={segment.clip_frames},format=yuv420p"
        if crossfade:
            # The edge copies for the fade ride on the same `tpad` as the
            # hold, and timestamps are rebuilt only after it.
            before, after = segment_padding(index, half_fades)
            pads: list[str] = []
            if before:
                pads.append(f"start={before}:start_mode=clone")
            if segment.hold_frames + after:
                pads.append(f"stop={segment.hold_frames + after}:stop_mode=clone")
            if pads:
                chain += ",tpad=" + ":".join(pads)
            # `setpts` leaves the stream without a frame rate on ffmpeg 7,
            # and `xfade` refuses one; `fps` restores it without retiming.
            chain += f",setpts=N/{options.fps}/TB,fps=fps={options.fps}"
        elif segment.hold_frames > 0:
            chain += f",tpad=stop_mode=clone:stop={segment.hold_frames}"
        filter_parts.append(f"{chain}[v{index}]")
        labels.append(f"v{index}")
    if crossfade:
        filter_parts.extend(
            xfade_chain(
                labels,
                [segment.output_start_frame for segment in segments[1:]],
                half_fades,
                options.fps,
                "vxf",
            )
        )
        video_chain = f"[vxf]fps=fps={options.fps}"
    else:
        video_chain = (
            "".join(f"[{label}]" for label in labels)
            + f"concat=n={len(segments)}:v=1:a=0,"
            + f"setpts=N/{options.fps}/TB,fps=fps={options.fps}"
        )
    filter_parts.extend(
        _video_output_parts(
            video_chain,
            subtitles_vtt=(
                vtt_path if options.subtitles_mode == "burned" else None
            ),
            actor_segments=actor_segments,
            actor_input_index=actor_input_index,
            speaker_indicator=speaker_indicator,
            fps=options.fps,
            over_layers=over_layers,
            over_input_index=over_input_index,
        )
    )
    filter_parts.extend(_audio_filter_parts(timings, options, audio_input_start))

    args.extend(_filter_complex_args(filter_parts))
    args.extend(["-map", "[vout]", "-map", "[aout]"])
    if soft_subtitles and subtitle_input_index is not None:
        args.extend(["-map", f"{subtitle_input_index}:s:0"])
    args.extend(
        _encode_args(
            timings=timings,
            soft_subtitles=soft_subtitles,
            language_code=language_code,
            output_path=output_path,
        )
    )
    return args


def build_composition_slides(
    segments: Sequence[AnimatedSegment],
    slide_html: Sequence[str],
    tweens: Sequence[Sequence[SlideTween]],
    fps: int,
) -> list[CompositionSlide]:
    """Place each slide's HTML in its clip slot.

    Slots are offset half a frame early, so a frame is sampled in the middle
    of a slot rather than on its edge, where float rounding in the browser
    could show the previous slide or neither.
    """
    slides: list[CompositionSlide] = []
    for segment, html, slide_tweens in zip(segments, slide_html, tweens):
        start = max(0.0, (segment.clip_start_frame - 0.5) / fps)
        end = (segment.clip_start_frame + segment.clip_frames - 0.5) / fps
        slides.append(
            CompositionSlide(
                slide_index=segment.slide_index,
                html=html,
                start_seconds=start,
                duration_seconds=end - start,
                tweens=slide_tweens,
                timeline_start_seconds=segment.clip_start_frame / fps,
            )
        )
    return slides


def _animation_cache_path(presentation_id: uuid.UUID) -> str:
    """The legacy per-deck plan cache; only read (by the animation service) and deleted."""
    return os.path.join(
        get_videos_directory(), str(presentation_id), LEGACY_PLAN_CACHE_FILENAME
    )


async def _stored_animation_plans(
    *,
    sql_session: AsyncSession,
    presentation: PresentationModel,
    cookie_header: Optional[str],
    composition: dict[str, Any],
    animated: Sequence[tuple[int, Any, str, Sequence[dict[str, Any]]]],
    on_progress: Optional[ProgressCallback],
) -> dict[int, list[SlideTween]]:
    """Tweens by position for `(position, slide_id, html, elements)`.

    Plans are stored on the slides at generation or editing time and are used
    as they are; the export never plans new animations.
    """

    async def _plan_progress(event: dict[str, Any]) -> None:
        await _emit_progress(
            on_progress, "animation-plan", event["done"], event["total"]
        )

    stored = await resolve_slide_animations(
        sql_session,
        presentation,
        cookie_header,
        on_progress=_plan_progress,
        composition=composition,
        stored_only=True,
    )
    plans: dict[int, list[SlideTween]] = {}
    for position, slide_id, _html, _elements in animated:
        plan = stored.get(slide_id)
        if plan is None:
            continue
        try:
            plans[position] = [SlideTween.from_dict(item) for item in plan["tweens"]]
        except (KeyError, TypeError, ValueError, AttributeError):
            LOGGER.warning(
                "Stored animation plan for slide %s is malformed; not animating it",
                slide_id,
            )
    return plans


async def _render_slide_pages(
    *,
    presentation: PresentationModel,
    cookie_header: Optional[str],
    tmp_dir: str,
    options: VideoRenderOptions,
    slide_count: int,
    on_progress: Optional[ProgressCallback],
) -> list[Any]:
    """Every slide as one PNG, through the same PDF export as `/export`."""
    export_result = await export_presentation(
        presentation.id,
        presentation.title or str(presentation.id),
        "pdf",
        cookie_header=cookie_header,
    )
    await _emit_progress(on_progress, "render", 0, slide_count)
    try:
        pages = await render_pdf_to_pngs_async(
            export_result.path, tmp_dir, target_height=options.height
        )
    except PdfRenderError as exc:
        raise PresentationVideoRenderError(
            f"Could not render presentation PDF to frames: {exc}"
        ) from exc
    await _emit_progress(on_progress, "render", len(pages), slide_count)

    if len(pages) != slide_count:
        raise PresentationVideoRenderError(
            f"Rendered PDF has {len(pages)} pages but the presentation "
            f"has {slide_count} slides; refusing to render a video "
            "that could misalign narration to the wrong slide"
        )
    return pages


def _still_slide_html(image_reference: str) -> str:
    # The PNG is already at the output resolution; it is placed in the
    # 1280x720 slide box the composition scales, sized to fill it exactly.
    return (
        f'<img src="{image_reference}" alt="" style="position:absolute;left:0;top:0;'
        f'width:{SLIDE_WIDTH}px;height:{SLIDE_HEIGHT}px;display:block">'
    )


@dataclass
class AnimatedRender:
    clip_path: str
    segments: list[AnimatedSegment]
    animated_slides: int
    # The alpha clip of the content over avatars, and each layered slide's
    # `(clip_start_frame, clip_frames)` in it.
    over_avatar_clip: Optional[str] = None
    over_avatar_slots: dict[int, tuple[int, int]] = field(default_factory=dict)
    # Why slides that should have been layered were not.
    avatar_motion: dict[int, AvatarMotionClip] = field(default_factory=dict)


def _layered_positions(timings: Sequence[SlideTiming]) -> list[int]:
    """Slides whose avatar has slide content layered over it."""
    return [
        position
        for position, timing in enumerate(timings)
        if _slide_actor(timing) == "video" and timing.avatar_layers_above > 0
    ]


def _check_composition(
    composed: Sequence[Any], ordered_slides: Sequence[SlideModel]
) -> None:
    if len(composed) != len(ordered_slides):
        raise AnimatedVideoUnavailableError(
            f"Slide HTML covers {len(composed)} slides but the presentation "
            f"has {len(ordered_slides)}"
        )
    for slide, entry in zip(ordered_slides, composed):
        if str(entry.get("id")) != str(slide.id):
            raise AnimatedVideoUnavailableError(
                "Slide HTML is out of step with the presentation's slides"
            )


def _composition_avatar_layers(
    composed: Sequence[Any], positions: Sequence[int]
) -> dict[int, tuple[str, str]]:
    """`(below, above)` HTML per slide in `positions` the composition split."""
    layers: dict[int, tuple[str, str]] = {}
    for position in positions:
        value = composed[position].get("avatar_layers")
        if (
            isinstance(value, dict)
            and isinstance(value.get("below"), str)
            and isinstance(value.get("above"), str)
        ):
            layers[position] = (value["below"], value["above"])
    return layers


def _one_frame_segments(count: int) -> list[AnimatedSegment]:
    return [
        AnimatedSegment(
            slide_index=index,
            output_start_frame=index,
            frames=1,
            clip_start_frame=index,
            clip_frames=1,
        )
        for index in range(count)
    ]


async def _render_avatar_layer_stills(
    *,
    layers: dict[int, tuple[str, str]],
    pages: Sequence[Any],
    chart_scripts: Optional[str],
    options: VideoRenderOptions,
    tmp_dir: str,
    resolver: AssetResolver = resolve_local_asset,
) -> dict[int, tuple[str, str]]:
    """The picture under and the transparent layer over each slide's avatar,
    as PNGs shaped like that slide's page.

    Both come from one HyperFrames render, one frame each, with alpha. The
    picture under the avatar paints the slide background, so it is opaque; it
    is flattened to the pages' RGB so every slide image decodes alike.
    """
    if not hyperframes_available():
        raise AvatarLayersUnavailableError(
            "The HyperFrames renderer is not installed on this server"
        )
    positions = sorted(layers)
    html = [part for position in positions for part in layers[position]]
    project_dir = os.path.join(tmp_dir, "avatar-layers")
    write_hyperframes_project(
        project_dir,
        build_composition_slides(
            _one_frame_segments(len(html)), html, [[] for _ in html], options.fps
        ),
        width=options.width,
        height=options.height,
        gsap_path=str(gsap_script_path()),
        chart_scripts=chart_scripts,
        resolver=resolver,
        transparent=True,
    )
    frames_dir = os.path.join(tmp_dir, "avatar-layer-frames")
    try:
        await render_hyperframes_project(
            project_dir, frames_dir, fps=options.fps, output_format="png-sequence"
        )
    except (HyperFramesRenderError, HyperFramesUnavailableError) as exc:
        raise AvatarLayersUnavailableError(str(exc)) from exc
    frames = sorted(name for name in os.listdir(frames_dir) if name.endswith(".png"))
    if len(frames) < len(html):
        raise AvatarLayersUnavailableError(
            f"The avatar layer render produced {len(frames)} frames, not {len(html)}"
        )
    rendered: dict[int, tuple[str, str]] = {}
    for number, position in enumerate(positions):
        below_path = os.path.join(frames_dir, frames[2 * number])
        above_path = os.path.join(frames_dir, frames[2 * number + 1])
        page = pages[position]
        with Image.open(below_path) as image:
            below = image.convert("RGB")
        if below.size != (page.width, page.height):
            below = below.resize((page.width, page.height), Image.Resampling.LANCZOS)
        flattened = os.path.join(frames_dir, f"below-{position}.png")
        below.save(flattened, format="PNG")
        rendered[position] = (flattened, above_path)
    return rendered


async def _render_over_avatar_clip(
    *,
    over_html: dict[int, str],
    segments: Sequence[AnimatedSegment],
    tweens: Sequence[Sequence[SlideTween]],
    options: VideoRenderOptions,
    chart_scripts: Optional[str],
    tmp_dir: str,
    resolver: AssetResolver = resolve_local_asset,
) -> tuple[str, dict[int, tuple[int, int]]]:
    """The content over avatars as one alpha clip, with the same entrances as
    the slides they belong to, back to back; and each slide's slot in it."""
    positions = sorted(over_html)
    slots: dict[int, tuple[int, int]] = {}
    over_segments: list[AnimatedSegment] = []
    clip_start = 0
    for position in positions:
        segment = segments[position]
        slots[position] = (clip_start, segment.clip_frames)
        over_segments.append(replace(segment, clip_start_frame=clip_start))
        clip_start += segment.clip_frames
    project_dir = os.path.join(tmp_dir, "hyperframes-over-avatar")
    write_hyperframes_project(
        project_dir,
        build_composition_slides(
            over_segments,
            [over_html[position] for position in positions],
            [tweens[position] for position in positions],
            options.fps,
        ),
        width=options.width,
        height=options.height,
        gsap_path=str(gsap_script_path()),
        chart_scripts=chart_scripts,
        resolver=resolver,
        transparent=True,
    )
    clip_path = os.path.join(tmp_dir, "animated-over-avatar.mov")
    try:
        await render_hyperframes_project(
            project_dir, clip_path, fps=options.fps, output_format="mov"
        )
    except (HyperFramesRenderError, HyperFramesUnavailableError) as exc:
        raise AvatarLayersUnavailableError(str(exc)) from exc
    return clip_path, slots


async def _render_avatar_motion_clip(
    *,
    composed: Sequence[dict[str, Any]],
    segments: Sequence[AnimatedSegment],
    timings: Sequence[SlideTiming],
    tweens: Sequence[Sequence[SlideTween]],
    options: VideoRenderOptions,
    tmp_dir: str,
) -> dict[int, AvatarMotionClip]:
    project_dir = os.path.join(tmp_dir, "hyperframes-avatar-motion")
    clip_path = os.path.join(tmp_dir, "animated-avatar.mov")
    motion: dict[int, AvatarMotionClip] = {}
    html: list[str] = []
    clip_segments: list[AnimatedSegment] = []
    clip_tweens: list[list[SlideTween]] = []
    clip_start = 0
    fps = options.fps
    lead = round(options.lead_in_seconds * fps)
    scale = options.width / SLIDE_WIDTH
    for position, (timing, entry, segment, plan) in enumerate(
        zip(timings, composed, segments, tweens)
    ):
        if _slide_actor(timing) != "video" or not timing.avatar_path or not timing.avatar_box:
            continue
        target = next(
            (element for element in entry.get("elements") or [] if element.get("kind") == "video"),
            None,
        )
        if target is None:
            continue
        tween = next((item for item in plan if item.target == target["id"]), None)
        if tween is None or not tween.from_values:
            continue

        # Stop just before the first neutral frame and let the normal actor
        # filter continue from there, on the same FPS grid and audio lead-in.
        frames = max(1, min(segment.frames, math.ceil(tween.end_seconds * fps - 1e-9)))
        x, y, width, height = box = scale_box(timing.avatar_box, options.width, options.height)
        radius = scale_radius(timing.avatar_radius, box, options.width)
        media = f"avatar-{position}.mp4"
        os.makedirs(project_dir, exist_ok=True)
        await run_ffmpeg([
            "-threads", "1", "-i", timing.avatar_path, "-an", "-filter_threads", "1",
            "-vf", (
                f"setpts=PTS-STARTPTS,fps={fps},{fit_filter(timing.avatar_fit, width, height)},"
                f"tpad=start={lead}:start_mode=clone:stop={frames}:stop_mode=clone,"
                f"trim=end_frame={frames},format=yuv420p"
            ),
            "-c:v", "libx264", "-threads", "1", "-crf", "12",
            os.path.join(project_dir, media),
        ])

        pivot = target["box"]
        origin_x = pivot["x"] + (pivot["width"] or 0) / 2
        origin_y = pivot["y"] + (pivot["height"] or 0) / 2
        # The media starts on the same frame as the tween. The small
        # negative offset avoids a float comparison excluding the first frame.
        start = max(0.0, (clip_start - 0.01) / fps)
        html.append(
            f'<div data-hf-el="{tween.target}" style="position:absolute;inset:0;'
            f'transform-origin:{origin_x:g}px {origin_y:g}px">'
            f'<video id="avatar-{position}" class="clip" src="{media}" muted playsinline '
            f'data-start="{start:.8f}" data-duration="{frames / fps:.8f}" '
            f'data-track-index="1" data-volume="0" '
            f'style="position:absolute;left:{x / scale:g}px;top:{y / scale:g}px;'
            f'width:{width / scale:g}px;height:{height / scale:g}px;'
            f'border-radius:{radius / scale:g}px;object-fit:cover"></video></div>'
        )
        clip_segments.append(replace(segment, clip_start_frame=clip_start, clip_frames=frames))
        clip_tweens.append([tween])
        motion[position] = AvatarMotionClip(clip_path, clip_start, frames)
        clip_start += frames

    if motion:
        write_hyperframes_project(
            project_dir,
            build_composition_slides(clip_segments, html, clip_tweens, fps),
            width=options.width,
            height=options.height,
            gsap_path=str(gsap_script_path()),
            transparent=True,
        )
        await render_hyperframes_project(project_dir, clip_path, fps=fps, output_format="mov")
    return motion


async def _render_animated_clip(
    *,
    sql_session: AsyncSession,
    presentation: PresentationModel,
    ordered_slides: Sequence[SlideModel],
    timings: Sequence[SlideTiming],
    options: VideoRenderOptions,
    cookie_header: Optional[str],
    tmp_dir: str,
    on_progress: Optional[ProgressCallback],
    composition: Optional[dict[str, Any]] = None,
    snapshot_plans: Optional[dict[str, Any]] = None,
    resolver: AssetResolver = resolve_local_asset,
) -> AnimatedRender:
    """Render the entrance of every slide into one silent HyperFrames clip.

    Template-v2 slides get their planned entrance; any other slide is placed
    in the clip as its still PDF frame for a single frame, so the encode
    treats every slide the same way. A slide with content layered over its
    avatar is split: the clip holds the slide under the avatar, and a second,
    alpha clip what is over it.
    """
    if not hyperframes_available():
        raise AnimatedVideoUnavailableError(
            "The HyperFrames renderer is not installed on this server"
        )
    gsap_path = str(gsap_script_path())

    if composition is None:
        composition = await _fetch_video_composition(presentation.id, cookie_header)
    composed = composition["slides"]
    _check_composition(composed, ordered_slides)

    animated = [
        (position, slide.id, entry["html"], entry.get("elements") or [])
        for position, (slide, entry) in enumerate(zip(ordered_slides, composed))
        if isinstance(entry.get("html"), str) and entry["html"]
    ]
    if snapshot_plans is None:
        plans = await _stored_animation_plans(
            sql_session=sql_session,
            presentation=presentation,
            cookie_header=cookie_header,
            composition=composition,
            animated=animated,
            on_progress=on_progress,
        )
    else:
        plans = {}
        for position, entry in enumerate(composed):
            plan = snapshot_plans.get(str(entry.get("id")))
            status = plan_status(plan, entry)
            if status == "stale_layout":
                raise AnimatedVideoUnavailableError(
                    f"Slide {ordered_slides[position].index + 1}: animation targets have changed"
                )
            if status in {"fresh", "stale_content"}:
                plans[position] = _validate_stored_tweens(plan["tweens"], entry)
        await _emit_progress(on_progress, "animation-plan", len(composed), len(composed))

    pages: Optional[list[Any]] = None
    if len(animated) < len(ordered_slides):
        pages = await _render_slide_pages(
            presentation=presentation,
            cookie_header=cookie_header,
            tmp_dir=tmp_dir,
            options=options,
            slide_count=len(ordered_slides),
            on_progress=on_progress,
        )

    project_dir = os.path.join(tmp_dir, "hyperframes")
    still_dir = os.path.join(project_dir, "stills")
    html_by_position = {position: html for position, _, html, _ in animated}
    slide_html: list[str] = []
    entrance: list[Optional[float]] = []
    tweens: list[list[SlideTween]] = []
    for position in range(len(ordered_slides)):
        if position in html_by_position:
            slide_tweens = plans.get(position) or []
            slide_html.append(html_by_position[position])
            entrance.append(slide_animation_end_seconds(slide_tweens))
            tweens.append(slide_tweens)
            continue
        assert pages is not None
        os.makedirs(still_dir, exist_ok=True)
        still_name = f"slide-{position}.png"
        shutil.copyfile(pages[position].path, os.path.join(still_dir, still_name))
        slide_html.append(_still_slide_html(f"stills/{still_name}"))
        entrance.append(None)
        tweens.append([])

    segments = plan_animated_segments(timings, entrance, options.fps)
    chart_scripts = composition.get("chart_scripts") or None
    try:
        avatar_motion = await _render_avatar_motion_clip(
            composed=composed,
            segments=segments,
            timings=timings,
            tweens=tweens,
            options=options,
            tmp_dir=tmp_dir,
        )
    except (FFmpegRuntimeError, HyperFramesRenderError, HyperFramesUnavailableError) as exc:
        LOGGER.warning("Could not render avatar entrance: %s", getattr(exc, "stderr_tail", ""))
        raise AnimatedVideoUnavailableError(f"Could not render avatar entrance: {exc}") from exc

    layers = {
        position: parts
        for position, parts in _composition_avatar_layers(
            composed, _layered_positions(timings)
        ).items()
        if position in html_by_position
    }
    missing_layers = (set(_layered_positions(timings)) & html_by_position.keys()) - layers.keys()
    if missing_layers and snapshot_plans is not None:
        position = min(missing_layers)
        raise AnimatedVideoUnavailableError(
            f"Slide {timings[position].slide_index + 1}: avatar layers are missing"
        )

    over_clip: Optional[str] = None
    over_slots: dict[int, tuple[int, int]] = {}
    if layers:
        try:
            over_clip, over_slots = await _render_over_avatar_clip(
                over_html={position: above for position, (_, above) in layers.items()},
                segments=segments,
                tweens=tweens,
                options=options,
                chart_scripts=chart_scripts,
                tmp_dir=tmp_dir,
                resolver=resolver,
            )
        except AvatarLayersUnavailableError as exc:
            raise AnimatedVideoUnavailableError(f"Could not render avatar layers: {exc}") from exc
        else:
            for position, (below, _) in layers.items():
                slide_html[position] = below

    write_hyperframes_project(
        project_dir,
        build_composition_slides(segments, slide_html, tweens, options.fps),
        width=options.width,
        height=options.height,
        gsap_path=gsap_path,
        chart_scripts=chart_scripts,
        resolver=resolver,
    )

    clip_path = os.path.join(tmp_dir, "animated.mp4")

    async def _clip_progress(percent: float, _message: str) -> None:
        await _emit_progress(on_progress, "animate", percent, 100)

    try:
        await render_hyperframes_project(
            project_dir, clip_path, fps=options.fps, on_progress=_clip_progress
        )
    except (HyperFramesRenderError, HyperFramesUnavailableError) as exc:
        tail = getattr(exc, "stderr_tail", "")
        if tail:
            LOGGER.warning("HyperFrames output tail:\n%s", tail[-4000:])
        raise AnimatedVideoUnavailableError(str(exc)) from exc

    return AnimatedRender(
        clip_path=clip_path,
        segments=segments,
        animated_slides=len(animated),
        over_avatar_clip=over_clip,
        over_avatar_slots=over_slots,
        avatar_motion=avatar_motion,
    )


async def _resolve_narration(
    *,
    presentation: PresentationModel,
    ordered_slides: Sequence[SlideModel],
    target_language: TTSLanguage,
    sql_session: AsyncSession,
    options: VideoRenderOptions,
    on_progress: Optional[ProgressCallback],
    slide_indexes: Optional[Sequence[int]] = None,
) -> tuple[dict[uuid.UUID, Any], Optional[SpeakerNoteAudioGenerationResult]]:
    if options.generate_missing_audio:

        async def _narration_progress(completed: int, total: int) -> None:
            await _emit_progress(on_progress, "narration", completed, total)

        narration_result = await generate_speaker_note_audios(
            presentation=presentation,
            slides=ordered_slides,
            language=target_language.code,
            sql_session=sql_session,
            voice=options.voice,
            slide_indexes=slide_indexes,
            on_progress=_narration_progress,
        )
        audios = narration_result.audios
        if slide_indexes is not None:
            # Cache matching still considers the complete deck and its existing narration.
            audios = await list_speaker_note_audios(
                sql_session, presentation_id=presentation.id, language=target_language.code
            )
    else:
        narration_result = None
        audios = await list_speaker_note_audios(
            sql_session,
            presentation_id=presentation.id,
            language=target_language.code,
        )
    return {audio.slide: audio for audio in audios}, narration_result


def _timing_presenter(
    slide: SlideModel,
    actor: Optional[SlideActor],
    audio_path: Optional[str],
    resolved: bool,
) -> dict[str, Any]:
    """The `SlideTiming` fields that say who presents a slide in the video.

    An avatar whose file has gone missing cannot be drawn, so its slide falls
    back to the bubble (or nothing) rather than failing the render.
    """
    if not resolved:
        return {}
    video = actor.video if actor is not None and actor.actor == "video" else None
    if video is not None and video.path and os.path.isfile(video.path):
        box = avatar_box(slide, video)
        return {
            "actor": "video",
            "avatar_id": video.id,
            "avatar_updated_at": video.updated_at,
            "avatar_path": video.path,
            "avatar_box": (
                float(box.position.x),
                float(box.position.y),
                float(box.size.width),
                float(box.size.height),
            ),
            "avatar_fit": AVATAR_FIT,
            "avatar_radius": avatar_border_radius(slide),
            "avatar_layers_above": items_above_video_placeholder(slide.ui),
            "avatar_animation_tweens": slide.animation.get("tweens") if isinstance(slide.animation, dict) else None,
        }
    return {"actor": "voice" if audio_path else "none"}


def _avatar_summary(
    actors: Sequence[SlideActor],
    timings: Sequence[SlideTiming],
    options: VideoRenderOptions,
) -> dict[str, Any]:
    """What the render did with the deck's avatars, for the response."""
    applied: list[int] = []
    stale: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    mismatched: list[dict[str, Any]] = []
    silent: list[int] = []
    for actor, timing in zip(actors, timings):
        index = actor.slide.index
        if actor.avatar_skipped is not None:
            skipped.append({"slide_index": index, "reason": actor.avatar_skipped})
            continue
        if actor.actor != "video" or actor.video is None:
            continue
        if _slide_actor(timing) != "video":
            skipped.append({"slide_index": index, "reason": "file_missing"})
            continue
        applied.append(index)
        if not timing.audio_path:
            # The avatar is a lip-sync of the slide's TTS, which is always the
            # soundtrack: without it the slide has no sound at all.
            silent.append(index)
        reason = avatar_stale_reason(actor.video, actor.slide, actor.audio)
        if reason is not None:
            stale.append({"slide_index": index, "reason": reason})
        video_seconds = actor.video.duration_seconds
        if (
            video_seconds is not None
            and timing.audio_seconds > 0
            and abs(video_seconds - timing.audio_seconds)
            > _AVATAR_DURATION_TOLERANCE_SECONDS
        ):
            mismatched.append(
                {
                    "slide_index": index,
                    "video_seconds": round(video_seconds, 3),
                    "audio_seconds": round(timing.audio_seconds, 3),
                }
            )
    return {
        "requested": options.avatars,
        "applied_slides": applied,
        "stale": stale,
        "skipped": skipped,
        "duration_mismatch": mismatched,
        "silent": silent,
    }


async def _build_timings(
    *,
    ordered_slides: Sequence[SlideModel],
    audio_by_slide: dict[uuid.UUID, Any],
    options: VideoRenderOptions,
    already_skipped: Sequence[dict[str, Any]],
    actors: Optional[Sequence[SlideActor]] = None,
) -> tuple[list[SlideTiming], list[dict[str, Any]]]:
    skipped: list[dict[str, Any]] = list(already_skipped)
    skipped_indexes = {entry["slide_index"] for entry in skipped}

    actor_by_slide = {actor.slide.id: actor for actor in actors or []}
    timings: list[SlideTiming] = []
    start = 0.0
    for page_index, slide in enumerate(ordered_slides):
        audio = audio_by_slide.get(slide.id)
        audio_path: Optional[str] = None
        text = ""
        audio_seconds = 0.0
        source_note_hash = ""
        audio_id: Optional[uuid.UUID] = None
        audio_updated_at: Optional[datetime] = None

        if audio is not None and audio.path and os.path.isfile(audio.path):
            audio_path = audio.path
            text = audio.text or ""
            source_note_hash = audio.source_note_hash or ""
            audio_id = audio.id
            audio_updated_at = audio.updated_at
            measured = await media_duration_seconds(audio.path)
            if measured is not None:
                audio_seconds = measured
            elif audio.duration_seconds:
                audio_seconds = audio.duration_seconds
            else:
                audio_seconds = options.min_slide_seconds
        elif slide.index not in skipped_indexes:
            skipped.append(
                {
                    "slide_index": slide.index,
                    "reason": "No narration audio available for this slide",
                }
            )
            skipped_indexes.add(slide.index)

        duration = max(
            options.lead_in_seconds + audio_seconds + options.lead_out_seconds,
            options.min_slide_seconds,
        )
        presenter = _timing_presenter(
            slide, actor_by_slide.get(slide.id), audio_path, actors is not None
        )
        timings.append(
            SlideTiming(
                slide_index=slide.index,
                page_index=page_index,
                audio_path=audio_path,
                text=text,
                audio_seconds=audio_seconds,
                start_seconds=start,
                duration_seconds=duration,
                slide_id=slide.id,
                audio_id=audio_id,
                source_note_hash=source_note_hash,
                audio_updated_at=audio_updated_at,
                **presenter,
            )
        )
        start += duration

    skipped.sort(key=lambda entry: entry["slide_index"])
    return timings, skipped


def _build_cues(timings: Sequence[SlideTiming], options: VideoRenderOptions) -> list[Cue]:
    cues: list[Cue] = []
    for timing in timings:
        if not timing.text or timing.audio_seconds <= 0:
            continue
        cues.extend(
            split_into_cues(
                timing.text,
                start_seconds=timing.start_seconds + options.lead_in_seconds,
                duration_seconds=timing.audio_seconds,
            )
        )
    return cues


def _video_slide_snapshot(presentation: PresentationModel, slides: Sequence[SlideModel]) -> dict[str, Any]:
    return {
        "fonts": presentation.fonts,
        "theme": presentation.theme,
        "slides": [
            slide.model_dump(
                mode="json",
                include={"id", "index", "ui", "html_content", "layout", "layout_group", "content", "animation", "properties", "speaker_note"},
            )
            for slide in slides
        ],
    }


async def _compile_video_snapshot(presentation_id: uuid.UUID, snapshot: dict[str, Any]) -> dict[str, Any]:
    url = f"{get_next_app_url().rstrip('/')}/api/video-composition/{presentation_id}"
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(url, json=snapshot)
        data = response.json()
        if response.is_error and isinstance(data, dict) and isinstance(data.get("detail"), str):
            raise PresentationVideoRenderError(data["detail"])
        response.raise_for_status()
    except (httpx.HTTPError, ValueError) as exc:
        raise PresentationVideoRenderError(f"Could not prepare slide HTML: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("slides"), list):
        raise PresentationVideoRenderError("The slide renderer returned an invalid composition")
    return data


async def _capture_slide_stills(
    composition: dict[str, Any], options: VideoRenderOptions, tmp_dir: str,
    *, resolver: AssetResolver = resolve_local_asset,
) -> list[RenderedPage]:
    entries = composition["slides"]
    markup = [entry["html"] for entry in entries]
    project_dir = os.path.join(tmp_dir, "static-slides")
    frames_dir = os.path.join(tmp_dir, "static-frames")
    try:
        write_hyperframes_project(
            project_dir,
            build_composition_slides(
                _one_frame_segments(len(markup)), markup, [[] for _ in markup], options.fps
            ),
            width=options.width,
            height=options.height,
            gsap_path=str(gsap_script_path()),
            chart_scripts=composition.get("chart_scripts") or None,
            resolver=resolver,
        )
        await render_hyperframes_project(
            project_dir, frames_dir, fps=options.fps, output_format="png-sequence",
        )
    except (HyperFramesRenderError, HyperFramesUnavailableError) as exc:
        raise PresentationVideoRenderError(f"Could not capture presentation slides: {exc}") from exc

    frames = sorted(name for name in os.listdir(frames_dir) if name.endswith(".png"))
    if len(frames) != len(entries):
        raise PresentationVideoRenderError(
            f"Slide capture produced {len(frames)} frames for {len(entries)} slides"
        )
    pages = []
    for index, name in enumerate(frames):
        path = os.path.join(frames_dir, name)
        with Image.open(path) as image:
            rgb = image.convert("RGB")
        rgb.save(path)
        pages.append(RenderedPage(path=path, index=index, width=rgb.width, height=rgb.height))
    return pages



def _video_preview_window(
    timings: Sequence[SlideTiming], position: int, options: VideoRenderOptions
) -> tuple[int, int]:
    spans = slide_frames(
        [(timing.start_seconds, timing.duration_seconds) for timing in timings], options.fps
    )
    halves = plan_half_fades([frames for _, frames in spans], options.crossfade_seconds, options.fps)
    start, frames = spans[position]
    before, after = segment_padding(position, halves)
    if options.speaker_indicator:
        for neighbor in (position - 1, position + 1):
            if not 0 <= neighbor < len(timings):
                continue
            if {_slide_actor(timings[position]), _slide_actor(timings[neighbor])} == {"voice", "video"}:
                morph = min(_presenter_morph_frames(options), frames // 2, spans[neighbor][1] // 2)
                if neighbor < position:
                    before = max(before, morph)
                else:
                    after = max(after, morph)
    return start - before, start + frames + after



def video_slide_range(slides: Sequence[SlideModel], slide_id: Optional[uuid.UUID], options: VideoRenderOptions) -> range:
    if slide_id is None:
        return range(len(slides))
    position = next((i for i, slide in enumerate(slides) if slide.id == slide_id), None)
    if position is None:
        raise PresentationVideoConfigurationError("The selected slide is no longer in this presentation")
    neighbors = int(options.crossfade_seconds > 0 or (
        options.avatars and options.speaker_indicator and _presenter_morph_frames(options) > 0
    ))
    return range(max(0, position - neighbors), min(len(slides), position + neighbors + 1))


def _media_hashes(timings: Sequence[SlideTiming]) -> dict[str, str]:
    hashes = {}
    for timing in timings:
        for path in (timing.audio_path, timing.avatar_path):
            if path and path not in hashes:
                try:
                    with open(path, "rb") as media:
                        hashes[path] = hashlib.file_digest(media, "sha256").hexdigest()
                except OSError as exc:
                    raise PresentationVideoRenderError(f"Slide {timing.slide_index + 1}: media could not be read") from exc
    return hashes


async def generate_presentation_video(
    *,
    presentation: PresentationModel,
    slides: Sequence[SlideModel],
    language: str,
    sql_session: AsyncSession,
    options: Optional[VideoRenderOptions] = None,
    regenerate: bool = False,
    cookie_header: Optional[str] = None,
    on_progress: Optional[ProgressCallback] = None,
    preview_slide_id: Optional[uuid.UUID] = None,
) -> PresentationVideoResult:
    """Render (or reuse) one narrated video of a deck, in one language/preset."""
    if not ffmpeg_available():
        raise PresentationVideoConfigurationError(MISSING_FFMPEG_MESSAGE)

    target_language = resolve_tts_language(language)
    opts = options or VideoRenderOptions()

    ordered_slides = sorted(slides, key=lambda slide: slide.index)
    preview_position = next(
        (i for i, slide in enumerate(ordered_slides) if slide.id == preview_slide_id), None
    ) if preview_slide_id is not None else None
    scope = video_slide_range(ordered_slides, preview_slide_id, opts)
    first, last = scope.start, scope.stop
    deck_size = len(ordered_slides)

    snapshot = _video_slide_snapshot(presentation, ordered_slides)
    snapshot_plans = {entry["id"]: entry.pop("animation", None) for entry in snapshot["slides"]}
    composition = None
    if any(entry["ui"] is not None or entry["html_content"] for entry in snapshot["slides"]):
        composition = await _compile_video_snapshot(presentation.id, snapshot)
        _check_composition(composition["slides"], ordered_slides)

    asset_markup = "".join(entry.get("html") or "" for entry in composition["slides"]) if composition else ""
    if composition:
        asset_markup += composition.get("chart_scripts") or ""
    asset_hashes = await asyncio.to_thread(composition_asset_hashes, asset_markup)
    fingerprint = {
        "slides": snapshot,
        "composition": composition,
        "assets": asset_hashes,
        "animations": {
            sid: {"tweens": plan.get("tweens"), "targets": plan.get("targets_signature")}
            for sid, plan in snapshot_plans.items() if isinstance(plan, dict)
        } if opts.animate else {},
    }
    visual_hash = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()

    audio_by_slide, narration_result = await _resolve_narration(
        presentation=presentation,
        ordered_slides=ordered_slides,
        target_language=target_language,
        sql_session=sql_session,
        options=opts,
        on_progress=on_progress,
        slide_indexes=[slide.index for slide in ordered_slides[first:last]] if preview_slide_id else None,
    )

    video_by_slide = {
        video.slide: video
        for video in await list_slide_videos(
            sql_session, presentation_id=presentation.id
        )
    }
    actors = resolve_slide_actors(
        ordered_slides,
        audio_by_slide,
        video_by_slide,
        language=target_language.code,
        avatars=opts.avatars,
    )
    for actor in actors[first:last]:
        if actor.actor == "video" and not os.path.isfile(actor.video.path or ""):
            raise PresentationVideoRenderError(f"Slide {actor.slide.index + 1}: avatar file could not be loaded")

    timings, skipped = await _build_timings(
        ordered_slides=ordered_slides,
        audio_by_slide=audio_by_slide,
        options=opts,
        already_skipped=narration_result.skipped if narration_result else [],
        actors=actors,
    )
    avatars = _avatar_summary(actors, timings, opts)

    bubble = resolve_bubble(presentation)
    bubble_box = (
        float(bubble.position.x),
        float(bubble.position.y),
        float(bubble.size.width),
        float(bubble.size.height),
    )
    media_hashes = await asyncio.to_thread(_media_hashes, timings)
    source_hash = compute_video_source_hash(
        timings=timings,
        language_code=target_language.code,
        options=opts,
        bubble_box=bubble_box if opts.speaker_indicator else None,
        visual_hash=visual_hash,
        media_hashes=media_hashes,
    )

    preview = None
    if preview_position is not None:
        start, end = _video_preview_window(timings, preview_position, opts)
        preview = {"slide_id": str(preview_slide_id), "start": start / opts.fps, "end": end / opts.fps}

    existing = await sql_session.scalar(
        select(PresentationVideoModel).where(
            PresentationVideoModel.presentation == presentation.id,
            PresentationVideoModel.language == target_language.code,
            PresentationVideoModel.preset == opts.preset,
        )
    )

    if (
        not regenerate
        and existing is not None
        and existing.source_hash == source_hash
        and existing.path
        and os.path.isfile(existing.path)
        and (opts.subtitles_mode != "soft" or os.path.isfile(existing.subtitle_path or ""))
    ):
        return PresentationVideoResult(
            video=existing,
            reused=True,
            skipped=skipped,
            narration=narration_result.summary() if narration_result else None,
            # A still fallback is stored under a hash that never matches, so
            # an animated preset that is reused is always an animated render.
            animation={"requested": True, "applied": True} if opts.animate else None,
            avatars=avatars,
            preview=preview,
        )

    if not timings:
        raise PresentationVideoRenderError("Presentation has no slides to render")

    animation: Optional[dict[str, Any]] = None
    if preview is not None and composition is not None:
        offset = round(timings[first].start_seconds * opts.fps) / opts.fps
        preview["start"] -= offset
        preview["end"] -= offset
        ordered_slides = ordered_slides[first:last]
        timings = [
            replace(timing, page_index=index, start_seconds=timing.start_seconds - offset)
            for index, timing in enumerate(timings[first:last])
        ]
        composition = {**composition, "slides": composition["slides"][first:last]}

    total_duration = timings[-1].start_seconds + timings[-1].duration_seconds
    log_memory(
        LOGGER,
        "presentation.video.render.start",
        presentation_id=str(presentation.id),
        language=target_language.code,
        preset=opts.preset,
    )

    temp_root = get_temp_directory_env() or None
    output_path: Optional[str] = None
    subtitle_output_path: Optional[str] = None
    with tempfile.TemporaryDirectory(dir=temp_root) as tmp_dir:
        try:
            if media_hashes:
                selected_media = {
                    path: media_hashes[path] for timing in timings
                    for path in (timing.audio_path, timing.avatar_path) if path
                }
                try:
                    staged = await asyncio.to_thread(
                        freeze_composition_assets, selected_media, os.path.join(tmp_dir, "media"),
                        resolve=lambda path: path if path in selected_media else None,
                    )
                except (HyperFramesRenderError, OSError) as exc:
                    raise PresentationVideoRenderError(f"Could not prepare narration or avatar media: {exc}") from exc
                timings = [replace(timing,
                    audio_path=staged(timing.audio_path) if timing.audio_path else None,
                    avatar_path=staged(timing.avatar_path) if timing.avatar_path else None,
                ) for timing in timings]
            resolver = resolve_local_asset
            if composition is not None:
                try:
                    resolver = await asyncio.to_thread(
                        freeze_composition_assets, asset_hashes, os.path.join(tmp_dir, "snapshot-assets")
                    )
                except (HyperFramesRenderError, OSError) as exc:
                    raise PresentationVideoRenderError(str(exc)) from exc
                legacy = [i for i, entry in enumerate(composition["slides"]) if not entry.get("html")]
                if legacy:
                    pdf = await _render_slide_pages(
                        presentation=presentation, cookie_header=cookie_header, tmp_dir=tmp_dir,
                        options=opts, slide_count=deck_size, on_progress=on_progress,
                    )
                    for i in legacy:
                        data = base64.b64encode(Path(pdf[first + i].path).read_bytes()).decode("ascii")
                        composition["slides"][i]["html"] = _still_slide_html("data:image/png;base64," + data)

            animated_render: Optional[AnimatedRender] = None
            if opts.animate:
                try:
                    animated_render = await _render_animated_clip(
                        sql_session=sql_session,
                        presentation=presentation,
                        ordered_slides=ordered_slides,
                        timings=timings,
                        options=opts,
                        cookie_header=cookie_header,
                        tmp_dir=tmp_dir,
                        on_progress=on_progress,
                        composition=composition,
                        snapshot_plans=snapshot_plans if composition is not None else None,
                        resolver=resolver,
                    )
                    animation = {
                        "requested": True,
                        "applied": True,
                        "animated_slides": animated_render.animated_slides,
                    }
                except (AnimatedVideoUnavailableError, HyperFramesRenderError, HyperFramesUnavailableError) as exc:
                    raise PresentationVideoRenderError(f"Could not render slide animations: {exc}") from exc

            vtt_path: Optional[str] = None
            cues: list[Cue] = []
            if opts.subtitles_mode != "none":
                cues = _build_cues(timings, opts)
                vtt_path = os.path.join(tmp_dir, "subtitles.vtt")
                write_webvtt(cues, vtt_path)

            pages: list[Any] = []
            concat_path = os.path.join(tmp_dir, "concat.txt")
            over_avatar_paths: dict[int, str] = {}
            layered = _layered_positions(timings)
            if animated_render is None:
                if composition and all(entry.get("html") for entry in composition["slides"]):
                    await _emit_progress(on_progress, "render", 0, len(timings))
                    pages = await _capture_slide_stills(composition, opts, tmp_dir, resolver=resolver)
                    await _emit_progress(on_progress, "render", len(pages), len(timings))
                else:
                    pages = await _render_slide_pages(
                        presentation=presentation,
                        cookie_header=cookie_header,
                        tmp_dir=tmp_dir,
                        options=opts,
                        slide_count=len(timings),
                        on_progress=on_progress,
                    )
                if layered:
                    try:
                        if composition is None:
                            composition = await _fetch_video_composition(
                                presentation.id, cookie_header
                            )
                        composed = composition["slides"]
                        _check_composition(composed, ordered_slides)
                        layers = _composition_avatar_layers(composed, layered)
                        missing = set(layered) - layers.keys()
                        if missing:
                            position = min(missing)
                            raise AvatarLayersUnavailableError(
                                f"Slide {timings[position].slide_index + 1}: avatar layers are missing"
                            )
                        rendered = (
                            await _render_avatar_layer_stills(
                                layers=layers,
                                pages=pages,
                                chart_scripts=composition.get("chart_scripts") or None,
                                options=opts,
                                tmp_dir=tmp_dir,
                                resolver=resolver,
                            )
                            if layers
                            else {}
                        )
                    except (
                        AvatarLayersUnavailableError,
                        AnimatedVideoUnavailableError,
                        HyperFramesRenderError,
                        HyperFramesUnavailableError,
                        httpx.HTTPError,
                    ) as exc:
                        raise PresentationVideoRenderError(f"Could not render avatar layers: {exc}") from exc
                    else:
                        for position, (below, above) in rendered.items():
                            pages[position] = replace(pages[position], path=below)
                            over_avatar_paths[position] = above
                _write_concat_file(pages, timings, concat_path)
            else:
                over_clip = animated_render.over_avatar_clip
                if over_clip is not None:
                    over_avatar_paths = {
                        position: over_clip
                        for position in animated_render.over_avatar_slots
                    }
            if layered:
                avatars["layered_slides"] = [
                    timings[position].slide_index for position in sorted(over_avatar_paths)
                ]

            speaker_indicator: Optional[SpeakerIndicatorFrames] = None
            if opts.speaker_indicator and any(
                _slide_actor(timing) == "voice" for timing in timings
            ):
                speaker_indicator = write_speaker_indicator_frames(
                    os.path.join(tmp_dir, "speaker-indicator"),
                    box=bubble_box,
                    width=opts.width,
                    height=opts.height,
                    fps=opts.fps,
                )

            video_id = existing.id if existing is not None and preview is None else uuid.uuid4()
            output_dir = os.path.join(get_videos_directory(), str(presentation.id))
            os.makedirs(output_dir, exist_ok=True)
            prefix = "preview-" if preview is not None else ""
            file_stub = f"{prefix}{target_language.code}-{opts.preset}-{uuid.uuid4().hex}"
            output_path = os.path.join(output_dir, f"{file_stub}.mp4")
            subtitle_output_path = (
                os.path.join(output_dir, f"{file_stub}.vtt")
                if opts.subtitles_mode == "soft"
                else None
            )

            if animated_render is not None:
                ffmpeg_args = build_animated_ffmpeg_args(
                    clip_path=animated_render.clip_path,
                    segments=animated_render.segments,
                    timings=timings,
                    vtt_path=vtt_path,
                    options=opts,
                    language_code=target_language.code,
                    output_path=output_path,
                    speaker_indicator=speaker_indicator,
                    over_avatar_clip=animated_render.over_avatar_clip,
                    over_avatar_slots=animated_render.over_avatar_slots,
                    avatar_motion=animated_render.avatar_motion,
                )
            else:
                ffmpeg_args = build_ffmpeg_args(
                    concat_path=concat_path,
                    image_paths=[page.path for page in pages],
                    timings=timings,
                    vtt_path=vtt_path,
                    options=opts,
                    language_code=target_language.code,
                    output_path=output_path,
                    speaker_indicator=speaker_indicator,
                    over_avatar_paths=over_avatar_paths,
                )

            preview_duration = total_duration
            if preview is not None:
                start, end = preview["start"], preview["end"]
                preview_duration = end - start
                trim_video_encode_args(ffmpeg_args, start, end)

            async def _encode_progress(progress: FFmpegProgress) -> None:
                await _emit_progress(
                    on_progress, "encode", progress.out_time_seconds, preview_duration
                )

            async with _get_encode_semaphore():
                try:
                    await run_ffmpeg(
                        ffmpeg_args,
                        total_duration_seconds=preview_duration,
                        on_progress=_encode_progress,
                    )
                except FFmpegRuntimeError as exc:
                    raise PresentationVideoRenderError(
                        f"ffmpeg failed while rendering the presentation video: {exc}"
                    ) from exc

            if subtitle_output_path is not None and vtt_path is not None:
                if preview is None:
                    shutil.copyfile(vtt_path, subtitle_output_path)
                else:
                    clipped_cues = [
                        Cue(max(cue.start_seconds, start) - start, min(cue.end_seconds, end) - start, cue.text)
                        for cue in cues if cue.start_seconds < end and cue.end_seconds > start
                    ]
                    write_webvtt(clipped_cues, subtitle_output_path)
            if preview is not None:
                preview.update(start=0.0, end=preview_duration)
        except Exception:
            remove_file(output_path)
            remove_file(subtitle_output_path)
            raise

    try:
        probe = await probe_media(output_path)
    except Exception:
        remove_file(output_path)
        remove_file(subtitle_output_path)
        raise
    try:
        size_bytes = os.path.getsize(output_path)
    except OSError:
        size_bytes = probe.size_bytes

    url = app_data_file_url(output_path)
    subtitle_url = (
        app_data_file_url(subtitle_output_path) if subtitle_output_path else None
    )

    old_paths: list[str] = []
    if existing is not None and preview is None:
        if existing.path and existing.path != output_path:
            old_paths.append(existing.path)
        if existing.subtitle_path and existing.subtitle_path != subtitle_output_path:
            old_paths.append(existing.subtitle_path)
        existing.language_name = target_language.name
        existing.path = output_path
        existing.url = url
        existing.subtitles_mode = opts.subtitles_mode
        existing.subtitle_path = subtitle_output_path
        existing.subtitle_url = subtitle_url
        existing.resolution = opts.resolution
        existing.width = opts.width
        existing.height = opts.height
        existing.fps = opts.fps
        existing.slide_count = len(timings)
        existing.duration_seconds = probe.duration_seconds
        existing.size_bytes = size_bytes
        existing.source_hash = source_hash
        existing.updated_at = get_current_utc_datetime()
        video_row = existing
    else:
        finished_at = get_current_utc_datetime()
        video_row = PresentationVideoModel(
            id=video_id,
            presentation=presentation.id,
            language=target_language.code,
            language_name=target_language.name,
            preset=opts.preset,
            path=output_path,
            url=url,
            subtitles_mode=opts.subtitles_mode,
            subtitle_path=subtitle_output_path,
            subtitle_url=subtitle_url,
            resolution=opts.resolution,
            width=opts.width,
            height=opts.height,
            fps=opts.fps,
            slide_count=len(timings),
            duration_seconds=probe.duration_seconds,
            size_bytes=size_bytes,
            source_hash=source_hash,
            created_at=finished_at,
            updated_at=finished_at,
        )

    if preview is None:
        try:
            sql_session.add(video_row)
            await sql_session.commit()
        except Exception:
            remove_file(output_path)
            remove_file(subtitle_output_path)
            raise
        await sql_session.refresh(video_row)

    # The old file(s) are only removed once the new row has committed
    # successfully, so a cached URL can never end up pointing at a file that
    # no longer exists, and a failed commit never orphans the fresh render.
    for old_path in old_paths:
        remove_file(old_path)

    log_memory(
        LOGGER,
        "presentation.video.render.finish",
        presentation_id=str(presentation.id),
        language=target_language.code,
        preset=opts.preset,
    )

    return PresentationVideoResult(
        video=video_row,
        reused=False,
        skipped=skipped,
        narration=narration_result.summary() if narration_result else None,
        animation=animation,
        avatars=avatars,
        preview=preview,
    )
