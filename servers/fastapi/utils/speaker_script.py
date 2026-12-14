"""A presenter's script split by slide, found in speaker notes guidance files.

People often attach the talk they want given, one block per slide ("SLIDE 0:
Title" between ruler lines, "## Slide 2 – Title", "[Slide 3]"), frequently a
transcript of a recorded talk. Each block is that slide's part of the script,
so its note can say what the presenter said instead of a summary of facts
picked from the whole document.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

# A whole line naming a slide by number, with an optional title after a
# separator. Prose that merely mentions a slide ("Slide 3 shows…") is not one.
_MARKER = re.compile(
    r"""^[\s#>*_\[(]*
    (?:slide|diapositiva|diapo|folie|l[áa]mina|slajd)
    \s*(?:n[.°º]?|no\.?|nr\.?|\#)?\s*
    (\d{1,3})
    [\s\])*_]*
    (?:[:.\-–—|)]+[\s*_]*(.*?))?
    [\s*_]*$""",
    re.IGNORECASE | re.VERBOSE,
)
_RULER = re.compile(r"^\s*[=\-_*~#]{3,}\s*$")
_BLANK_LINES = re.compile(r"\n\s*\n+")
_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+|\n\s*\n")


@dataclass(frozen=True)
class ScriptPart:
    title: str
    text: str


@dataclass(frozen=True)
class Script:
    parts: list[ScriptPart]
    # Text before the first slide marker: not any slide's talk.
    preamble: str


def _block(lines: list[str]) -> str:
    text = "\n".join(line for line in lines if not _RULER.match(line)).strip()
    return _BLANK_LINES.sub("\n\n", text)


def parse_script(text: str) -> Optional[Script]:
    """The script parts of `text`, or None when it isn't split by slide."""
    preamble: list[str] = []
    parts: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        marker = _MARKER.match(line)
        if marker:
            parts.append(((marker.group(2) or "").strip(" *_"), []))
        elif parts:
            parts[-1][1].append(line)
        else:
            preamble.append(line)
    if len(parts) < 2:
        return None
    return Script(
        parts=[ScriptPart(title=title, text=_block(lines)) for title, lines in parts],
        preamble=_block(preamble),
    )


def find_script(material: list[dict[str, str]]) -> Optional[tuple[int, Script]]:
    """The first guidance file split by slide, with its position in `material`."""
    for position, item in enumerate(material):
        script = parse_script(item["text"])
        if script is not None:
            return position, script
    return None


def script_sentences(script: Script) -> list[tuple[int, str]]:
    """Every sentence of the script, in order, with the part it comes from.

    Slides are matched to the script by sentence, so a part spread over
    several slides is shared out exactly, with nothing said twice.
    """
    return [
        (index, sentence.strip())
        for index, part in enumerate(script.parts)
        for sentence in _SENTENCE_BREAK.split(part.text)
        if sentence.strip()
    ]


def ranges_from_starts(
    starts: dict[int, int], *, slide_count: int, sentence_count: int
) -> dict[int, list[int]]:
    """Each slide's sentences as `[start, end)`, or `[]` when it has none.

    A slide's talk runs from its first sentence to the next talking slide's.
    A start that is out of range or not after the previous one is dropped.
    """
    kept: list[tuple[int, int]] = []
    for slide in range(slide_count):
        start = starts.get(slide)
        if type(start) is int and 0 <= start < sentence_count and (
            not kept or start > kept[-1][1]
        ):
            kept.append((slide, start))
    ranges: dict[int, list[int]] = {slide: [] for slide in range(slide_count)}
    for position, (slide, start) in enumerate(kept):
        end = kept[position + 1][1] if position + 1 < len(kept) else sentence_count
        ranges[slide] = [start, end]
    return ranges


def _part_starts(script: Script) -> list[Optional[int]]:
    """The number of each part's first sentence; None for a part with none."""
    starts: list[Optional[int]] = [None] * len(script.parts)
    for number, (part, _) in reversed(list(enumerate(script_sentences(script)))):
        starts[part] = number
    return starts


def _ranges_from_parts(
    script: Script, parts_by_slide: dict[int, list[int]]
) -> dict[int, list[int]]:
    part_starts = _part_starts(script)
    starts = {}
    for slide, parts in parts_by_slide.items():
        first = next((part_starts[part] for part in parts if part_starts[part] is not None), None)
        if first is not None:
            starts[slide] = first
    return ranges_from_starts(
        starts,
        slide_count=len(parts_by_slide),
        sentence_count=len(script_sentences(script)),
    )


def positional_ranges(script: Script) -> dict[int, list[int]]:
    """One part per slide, in order: a deck made with its script."""
    return _ranges_from_parts(script, {part: [part] for part in range(len(script.parts))})


def proportional_ranges(script: Script, slide_count: int) -> dict[int, list[int]]:
    """Spread the parts over the slides by position: the fallback mapping."""
    part_count = len(script.parts)
    parts_by_slide: dict[int, list[int]] = {slide: [] for slide in range(slide_count)}
    if slide_count >= part_count:
        for part in range(part_count):
            parts_by_slide[part * slide_count // part_count].append(part)
    else:
        for slide in range(slide_count):
            start = slide * part_count // slide_count
            parts_by_slide[slide] = list(range(start, (slide + 1) * part_count // slide_count))
    return _ranges_from_parts(script, parts_by_slide)
