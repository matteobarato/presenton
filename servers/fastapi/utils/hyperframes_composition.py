"""Build the HyperFrames project for an animated presentation video.

One composition holds every animated slide back to back. Each slide is a
timed `.clip` section whose length is only its entrance window, not its full
on-screen time. The narration-length hold after the entrance is a still frame,
and ffmpeg extends it far more cheaply than a browser can capture it (see
`build_animated_ffmpeg_args` in the video service). The slide HTML is the
Template-v2 fragment the PDF export renders, scaled from its 1280x720 layout
to the output resolution, so the last frame of every entrance is the exported
slide.

The GSAP code is generated here from validated tween data
(`utils/llm_calls/generate_slide_animations.py`); nothing in the composition is
written by the LLM. Every asset the slides reference that lives on this
server (images, fonts, chart scripts) is copied into the project, so the
render reads only local files and never goes through the app's authenticated
asset routes.
"""

from __future__ import annotations

import base64
import hashlib
import html as html_lib
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional, Sequence
from urllib.parse import unquote, urlparse

from utils.hyperframes_runner import HyperFramesRenderError
from utils.asset_directory_utils import resolve_app_path_to_filesystem
from utils.llm_calls.generate_slide_animations import ANIMATION_PROPERTIES, SlideTween

LOGGER = logging.getLogger(__name__)

COMPOSITION_ID = "deck"
SLIDE_WIDTH = 1280
SLIDE_HEIGHT = 720

_ATTRIBUTE_URL = re.compile(r"""(\s(?:src|href|xlink:href)\s*=\s*)(["'])(.*?)\2""", re.IGNORECASE)
_CSS_URL = re.compile(r"url\(\s*(&quot;|\"|')?(.*?)(?:&quot;|\"|')?\s*\)")
_SMART_FRAME = re.compile(r'(<iframe data-presenton-smart[^>]*?srcdoc=")([^"]+)(")')
_SMART_SOURCE = re.compile(r'(<textarea hidden id="presenton-smart-source">)(.*?)(</textarea>)', re.DOTALL)
_LOCAL_PREFIXES = ("/app_data/", "/static/", "/vendor/")

AssetResolver = Callable[[str], Optional[str]]


@dataclass
class CompositionSlide:
    """One slide's slot in the composition, in composition seconds."""

    slide_index: int
    html: str
    start_seconds: float
    duration_seconds: float
    tweens: Sequence[SlideTween] = field(default_factory=list)
    # Where the slide's entrance is anchored on the timeline. The slot itself
    # may open slightly earlier (see `build_composition_slides`), so tween
    # delays are counted from here rather than from `start_seconds`.
    timeline_start_seconds: Optional[float] = None

    @property
    def anchor_seconds(self) -> float:
        if self.timeline_start_seconds is None:
            return self.start_seconds
        return self.timeline_start_seconds


def _nextjs_public_root() -> Path:
    return Path(__file__).resolve().parents[2] / "nextjs" / "public"


def _local_asset_path(url: str) -> Optional[str]:
    parsed = urlparse(url)
    if parsed.scheme and parsed.scheme not in {"http", "https"}:
        return None
    if parsed.netloc and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        origins = [urlparse(os.getenv(key) or "") for key in ("NEXT_PUBLIC_URL", "NEXT_PUBLIC_FAST_API")]
        if not any(parsed.netloc == origin.netloc and parsed.scheme in {"", origin.scheme} for origin in origins):
            return None
    path = unquote(parsed.path)
    return path if path.startswith(_LOCAL_PREFIXES) else None


def resolve_local_asset(url: str) -> Optional[str]:
    """Filesystem path for an asset this server hosts, or None if it is remote.

    `/app_data/` paths go through the same ownership check the asset routes
    apply, so a slide can only pull in files its owner could open.
    """
    if not url or url.startswith(("data:", "blob:", "#")):
        return None
    path = _local_asset_path(url)
    if path is None:
        return None
    if path.startswith("/vendor/"):
        root = _nextjs_public_root().resolve()
        candidate = (root / path.lstrip("/")).resolve()
        if root in candidate.parents and candidate.is_file():
            return str(candidate)
        return None
    return resolve_app_path_to_filesystem(path)


class _AssetCollector:
    def __init__(self, assets_dir: str, resolver: AssetResolver):
        self.assets_dir = assets_dir
        self.resolver = resolver
        self.copied: dict[str, str] = {}
        self.unresolved: set[str] = set()

    def local_reference(self, raw_url: str) -> Optional[str]:
        url = html_lib.unescape(raw_url).strip()
        if url in self.copied:
            return self.copied[url]
        source = self.resolver(url)
        if source is None:
            if _local_asset_path(url) is not None:
                self.unresolved.add(url)
            return None
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:20]
        extension = os.path.splitext(source)[1].lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", extension):
            extension = ""
        name = f"{digest}{extension}"
        destination = os.path.join(self.assets_dir, name)
        if not os.path.exists(destination):
            os.makedirs(self.assets_dir, exist_ok=True)
            shutil.copyfile(source, destination)
        reference = f"assets/{name}"
        self.copied[url] = reference
        return reference

    def rewrite(self, markup: str, *, frame: bool = False) -> str:
        def attribute(match: re.Match[str]) -> str:
            reference = self.local_reference(match.group(3))
            if reference is None:
                return match.group(0)
            return f"{match.group(1)}{match.group(2)}{reference}{match.group(2)}"

        def css(match: re.Match[str]) -> str:
            reference = self.local_reference(match.group(2))
            if reference is None:
                return match.group(0)
            if frame and Path(reference).suffix.lower() in {".ttf", ".woff", ".woff2", ".otf"}:
                path = Path(self.assets_dir) / Path(reference).name
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                return f"url(data:font/{path.suffix[1:]};base64,{encoded})"
            # Unquoted: the reference is hex plus an extension, and a quote
            # here could close the style attribute this url() sits in.
            return f"url({reference})"

        def smart_frame(match: re.Match[str]) -> str:
            document = html_lib.unescape(match.group(2))

            def smart_source(source: re.Match[str]) -> str:
                rewritten = self.rewrite(html_lib.unescape(source.group(2)), frame=True)
                return source.group(1) + html_lib.escape(rewritten, quote=True) + source.group(3)

            document = _SMART_SOURCE.sub(smart_source, self.rewrite(document, frame=True))
            return match.group(1) + html_lib.escape(document, quote=True) + match.group(3)

        def urls(document: str) -> str:
            return _CSS_URL.sub(css, _ATTRIBUTE_URL.sub(attribute, document))

        if frame:
            return urls(markup)
        fragments = []
        start = 0
        for match in _SMART_FRAME.finditer(markup):
            fragments.extend((urls(markup[start:match.start()]), smart_frame(match)))
            start = match.end()
        fragments.append(urls(markup[start:]))
        return "".join(fragments)


def localize_assets(
    markup: str, assets_dir: str, resolver: AssetResolver = resolve_local_asset, *, strict: bool = False
) -> str:
    collector = _AssetCollector(assets_dir, resolver)
    rewritten = collector.rewrite(markup)
    if strict and collector.unresolved:
        raise HyperFramesRenderError("Slide assets could not be loaded: " + ", ".join(sorted(collector.unresolved)))
    for url in sorted(collector.unresolved):
        LOGGER.warning("animated video: could not localize slide asset %s", url)
    return rewritten


def composition_asset_hashes(markup: str) -> dict[str, str]:
    """Fingerprint local asset bytes with the same URL handling as the renderer."""
    resolved: dict[str, str] = {}

    def record(url: str) -> None:
        if url not in resolved:
            path = resolve_local_asset(url)
            if path is not None:
                with open(path, "rb") as source:
                    resolved[url] = hashlib.file_digest(source, "sha256").hexdigest()
        return None

    _AssetCollector("", record).rewrite(markup)
    return resolved


def freeze_composition_assets(
    asset_hashes: dict[str, str], directory: str, *, resolve: AssetResolver = resolve_local_asset
) -> AssetResolver:
    """Stage resolved resource bytes for every project in the render."""
    paths: dict[str, str] = {}
    if asset_hashes:
        os.makedirs(directory, exist_ok=True)
    for url, digest in asset_hashes.items():
        source = resolve(url)
        if source is None:
            raise HyperFramesRenderError(f"Slide resource disappeared before capture: {url}")
        destination = os.path.join(directory, digest + Path(source).suffix)
        if not os.path.isfile(destination):
            shutil.copyfile(source, destination)
            with open(destination, "rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise HyperFramesRenderError(f"Slide resource changed before capture: {url}")
        paths[url] = destination
    return paths.get


def scope_slide_targets(markup: str, slide_index: int) -> str:
    """Make the fragment's `e{n}` ids unique across the whole composition."""
    return markup.replace('data-hf-el="e', f'data-hf-el="s{slide_index}-e')


def target_selector(slide_index: int, target: str) -> str:
    return f'[data-hf-el="s{slide_index}-{target}"]'


def _tween_vars(tween: SlideTween) -> tuple[dict[str, object], dict[str, object]]:
    from_vars: dict[str, object] = {}
    to_vars: dict[str, object] = {}
    for name, value in tween.from_values.items():
        if name not in ANIMATION_PROPERTIES:
            continue
        neutral = ANIMATION_PROPERTIES[name][2]
        if name == "blur":
            from_vars["filter"] = f"blur({value:g}px)"
            to_vars["filter"] = "blur(0px)"
        else:
            from_vars[name] = value
            to_vars[name] = neutral
    to_vars["duration"] = tween.duration
    to_vars["ease"] = tween.ease
    return from_vars, to_vars


def timeline_entries(slides: Sequence[CompositionSlide]) -> list[dict[str, object]]:
    entries: list[dict[str, object]] = []
    for slide in slides:
        for tween in slide.tweens:
            from_vars, to_vars = _tween_vars(tween)
            if not from_vars:
                continue
            entries.append(
                {
                    "sel": target_selector(slide.slide_index, tween.target),
                    "from": from_vars,
                    "to": to_vars,
                    "at": round(slide.anchor_seconds + tween.delay, 4),
                }
            )
    return entries


def _script_json(value: object) -> str:
    return json.dumps(value, separators=(",", ":")).replace("</", "<\\/")


def timeline_script(entries: Sequence[dict[str, object]], total_seconds: float) -> str:
    # The timeline is registered only once fonts and charts have settled, so
    # HyperFrames never captures a frame of a half-drawn slide.
    return (
        "(function(){"
        f"var entries={_script_json(list(entries))};"
        "var tl=gsap.timeline({paused:true});"
        "entries.forEach(function(e){var el=document.querySelectorAll(e.sel);"
        "if(el.length)tl.fromTo(el,e.from,e.to,e.at)});"
        f"tl.set({{}},{{}},{total_seconds:.4f});"
        "function register(){window.__timelines=window.__timelines||{};"
        f"window.__timelines[{_script_json(COMPOSITION_ID)}]=tl}}"
        "var smart=Array.from(document.querySelectorAll('iframe[data-presenton-smart]'));"
        "var ready=new Map();window.addEventListener('message',function(event){"
        "var frame=smart.find(function(item){return item.contentWindow===event.source});"
        "if(frame&&event.data&&typeof event.data.presentonSmartReady==='boolean')ready.set(frame,event.data)});"
        "function wait(){var c=window.__PRESENTON_JSON_CHARTS__;"
        "if((c&&c.status==='pending')||ready.size!==smart.length){setTimeout(wait,25);return}"
        "if(c&&c.status==='error')throw new Error(c.message||'Chart failed to render');"
        "for(var status of ready.values())if(!status.presentonSmartReady)throw new Error(status.error);"
        "register()}"
        "document.body.getBoundingClientRect();"
        "Promise.all([document.fonts.ready,...Array.from(document.images,function(img){return img.decode()})])"
        ".then(function(){var broken=Array.from(document.fonts).find(function(face){return face.status==='error'});"
        "if(broken)throw new Error('Font could not be loaded: '+broken.family);wait()})"
        ".catch(function(error){console.error('Slide resources could not be loaded',error);throw error})"
        "})();"
    )


def _seconds(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


_STYLE_BLOCK = re.compile(r"(<style[^>]*>)(.*?)(</style>)", re.DOTALL | re.IGNORECASE)
_FONT_FACE_RULE = re.compile(r"@font-face\s*\{[^{}]*\}", re.IGNORECASE)


def _hoist_font_faces(fragments: Sequence[str]) -> tuple[list[str], str]:
    """Take the `@font-face` rules out of each slide's styles, once each, for the page head.

    Every slide fragment declares its fonts, and HyperFrames embeds each declared face as a
    base64 font, so per-slide copies multiplied the page by the slide count (222 MB for 38
    slides) and it could not load in time. Faces are page-wide anyway; when two rules differ
    for the same face, the one declared last still wins.
    """
    faces: dict[str, None] = {}

    def strip(match: re.Match[str]) -> str:
        for rule in _FONT_FACE_RULE.findall(match.group(2)):
            faces.pop(rule, None)
            faces[rule] = None
        return match.group(1) + _FONT_FACE_RULE.sub("", match.group(2)) + match.group(3)

    stripped = [_STYLE_BLOCK.sub(strip, fragment) for fragment in fragments]
    return stripped, "".join(faces)


def build_composition_html(
    slides: Sequence[CompositionSlide],
    *,
    width: int,
    height: int,
    chart_scripts: Optional[str] = None,
    transparent: bool = False,
) -> str:
    """The composition page. `transparent` leaves everything the slides do not
    paint see-through, for a layer rendered with alpha; HyperFrames would not
    clear the page's own backgrounds itself."""
    total_seconds = sum(slide.duration_seconds for slide in slides)
    page_background, root_background = (
        ("transparent", "transparent") if transparent else ("#000", "#fff")
    )
    scale = width / SLIDE_WIDTH
    fragments, font_faces = _hoist_font_faces([slide.html for slide in slides])
    sections = "".join(
        f'<section id="s{slide.slide_index}" class="clip" '
        f'data-start="{_seconds(slide.start_seconds)}" '
        f'data-duration="{_seconds(slide.duration_seconds)}" data-track-index="0">'
        f'<div class="hf-slide">{scope_slide_targets(fragment, slide.slide_index)}</div>'
        "</section>"
        for slide, fragment in zip(slides, fragments)
    )
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="UTF-8">'
        f'<meta name="viewport" content="width={width}, height={height}">'
        '<script src="vendor/gsap.min.js"></script>'
        f"<style>{font_faces}</style>"
        "<style>"
        f"html,body{{margin:0;background:{page_background}}}"
        "body{font-family:Arial,Helvetica,sans-serif}"
        "*,*::before,*::after{box-sizing:border-box}"
        f"#root{{position:relative;width:{width}px;height:{height}px;overflow:hidden;"
        f"background:{root_background}}}"
        "#root>.clip{position:absolute;inset:0;overflow:hidden}"
        f".hf-slide{{position:absolute;left:0;top:0;width:{SLIDE_WIDTH}px;height:{SLIDE_HEIGHT}px;"
        f"transform-origin:0 0;transform:scale({scale:g})}}"
        "</style></head><body>"
        f'<div id="root" data-composition-id="{COMPOSITION_ID}" data-start="0" '
        f'data-duration="{_seconds(total_seconds)}" data-width="{width}" data-height="{height}">'
        f"{sections}</div>"
        f"{chart_scripts or ''}"
        f"<script>{timeline_script(timeline_entries(slides), total_seconds)}</script>"
        "</body></html>\n"
    )


def write_hyperframes_project(
    project_dir: str,
    slides: Sequence[CompositionSlide],
    *,
    width: int,
    height: int,
    gsap_path: str,
    chart_scripts: Optional[str] = None,
    resolver: AssetResolver = resolve_local_asset,
    transparent: bool = False,
) -> str:
    """Write `index.html`, GSAP and every local asset into `project_dir`."""
    os.makedirs(os.path.join(project_dir, "vendor"), exist_ok=True)
    shutil.copyfile(gsap_path, os.path.join(project_dir, "vendor", "gsap.min.js"))
    collector = _AssetCollector(os.path.join(project_dir, "assets"), resolver)
    localized = []
    for slide in slides:
        markup = collector.rewrite(slide.html)
        if collector.unresolved:
            missing = ", ".join(sorted(collector.unresolved))
            raise HyperFramesRenderError(f"Slide {slide.slide_index + 1}: assets could not be loaded: {missing}")
        localized.append(replace(slide, html=markup))
    scripts = collector.rewrite(chart_scripts) if chart_scripts else None
    if collector.unresolved:
        missing = ", ".join(sorted(collector.unresolved))
        raise HyperFramesRenderError(f"Chart resources could not be loaded: {missing}")
    markup = build_composition_html(
        localized,
        width=width,
        height=height,
        chart_scripts=scripts,
        transparent=transparent,
    )
    index_path = os.path.join(project_dir, "index.html")
    with open(index_path, "w", encoding="utf-8") as handle:
        handle.write(markup)
    return index_path
