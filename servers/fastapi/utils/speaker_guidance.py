import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from utils.speaker_script import Script, find_script, script_sentences


MATERIAL_BUDGET = 12_000
PASSAGE_SIZE = 1_200
WORD = re.compile(r"[^\W\d_]{4,}")
# How much of the script around an added slide its note is shown.
SCRIPT_CONTEXT_CHARACTERS = 600


def _passages(text: str):
    while len(text) > PASSAGE_SIZE:
        window = text[:PASSAGE_SIZE]
        # Prefer paragraph or sentence breaks in the latter half of the window.
        end = next(
            (
                position + len(separator)
                for separator in ("\n\n", "\n", ". ", " ")
                if (position := window.rfind(separator, PASSAGE_SIZE // 2)) != -1
            ),
            PASSAGE_SIZE,
        )
        yield text[:end].strip()
        text = text[end:].lstrip()
    if text:
        yield text


def _tokens(text: str) -> set[str]:
    return set(WORD.findall(text.casefold()))


def _head(text: str) -> str:
    if len(text) <= SCRIPT_CONTEXT_CHARACTERS:
        return text
    return text[:SCRIPT_CONTEXT_CHARACTERS].rsplit(" ", 1)[0] + "…"


def _tail(text: str) -> str:
    if len(text) <= SCRIPT_CONTEXT_CHARACTERS:
        return text
    return "…" + text[-SCRIPT_CONTEXT_CHARACTERS:].split(" ", 1)[-1]


@dataclass
class SpeakerGuidance:
    text: str
    material: list[dict[str, str]]
    source_notes: dict[int, str]
    # Slide position -> the [start, end) sentences of the presenter's script
    # it says ([] for none). None: a script file is read like any other file.
    script_ranges: Optional[dict[int, list[int]]] = None
    script: Optional[Script] = field(init=False, default=None)
    _sentences: list[tuple[int, str]] = field(init=False, repr=False, default_factory=list)
    _full_material: str = field(init=False, repr=False)
    _chunks: list[tuple[str, set[str]]] = field(init=False, repr=False)
    _frequency: Counter[str] = field(init=False, repr=False)

    def __post_init__(self):
        references = self.material
        found = find_script(self.material) if self.script_ranges is not None else None
        if found:
            self._sentences = script_sentences(found[1])
            if not any(self.script_text(slide) for slide in self.script_ranges):
                # No slide says any of it: the script is only background.
                found, self._sentences = None, []
        if found:
            position, self.script = found
            preamble = (
                [{"name": self.material[position]["name"], "text": self.script.preamble}]
                if self.script.preamble
                else []
            )
            references = [*self.material[:position], *preamble, *self.material[position + 1 :]]
        self._full_material = "\n\n".join(
            f"{item['name']}\n{item['text']}" for item in references
        )
        self._chunks = []
        self._frequency = Counter()
        if len(self._full_material) > MATERIAL_BUDGET:
            self._chunks = [
                (f"{item['name']}\n{passage}", _tokens(passage))
                for item in references
                for passage in _passages(item["text"])
            ]
            self._frequency.update(word for _, words in self._chunks for word in words)

    def references_for(self, slide_text: str) -> str:
        if not self._chunks:
            return self._full_material
        query = _tokens(slide_text)

        def score(index: int) -> float:
            return sum(
                1 / self._frequency[word]
                for word in sorted(query & self._chunks[index][1])
            )

        ranked = sorted(range(len(self._chunks)), key=score, reverse=True)
        selected = []
        remaining = MATERIAL_BUDGET + 2
        for index in ranked:
            length = len(self._chunks[index][0]) + 2
            if length <= remaining:
                selected.append(index)
                remaining -= length
        return "\n\n".join(self._chunks[index][0] for index in sorted(selected))

    def script_text(self, index: int) -> str:
        """The sentences of the script this slide says; "" when it has none."""
        span = (self.script_ranges or {}).get(index) or []
        if len(span) != 2:
            return ""
        paragraphs: list[list[str]] = []
        last_part = None
        for part, sentence in self._sentences[max(0, span[0]) : span[1]]:
            if part != last_part:
                paragraphs.append([])
                last_part = part
            paragraphs[-1].append(sentence)
        return "\n\n".join(" ".join(paragraph) for paragraph in paragraphs)

    def is_scripted(self, index: int) -> bool:
        return self.script is not None and bool(self.script_text(index))

    def text_section(self) -> str:
        return f"# Speaker Guidance:\n{self.text}\n\n" if self.text else ""

    def _neighbours(self, index: int) -> tuple[str, str]:
        """The end of the script before this slide and the start of the one after."""
        scripted = sorted(slide for slide in self.script_ranges or {} if self.is_scripted(slide))
        before = [slide for slide in scripted if slide < index]
        after = [slide for slide in scripted if slide > index]
        return (
            _tail(self.script_text(before[-1])) if before else "",
            _head(self.script_text(after[0])) if after else "",
        )

    def _bridge_sections(self, index: int) -> str:
        before, after = self._neighbours(index)
        return (
            (f"# Presenter Script Before This Slide:\n{before}\n\n" if before else "")
            + (f"# Presenter Script After This Slide:\n{after}\n\n" if after else "")
            + "# Added Slide:\nThis slide has no part of the presenter's script; it was added "
            "to the deck. Write a short note in the presenter's voice and register, based on "
            "this slide, that leads from the script before it to the script after it without "
            "repeating either: never repeat a greeting, closing or announcement the script "
            "already makes. A cover, section or presenter slide needs one to three "
            "sentences; a content slide follows the narration length below.\n\n"
        )

    def slide_sections(self, index: int, slide_text: str) -> str:
        if self.is_scripted(index):
            before, after = self._neighbours(index)
            return (
                self.text_section()
                + (f"# Previous Slide's Script (already said):\n{before}\n\n" if before else "")
                + f"# Presenter Script For This Slide: START\n{self.script_text(index)}\n"
                "# Presenter Script For This Slide: END\n\n"
                + (f"# Next Slide's Script (said there, not here):\n{after}\n\n" if after else "")
            )
        references = self.references_for(slide_text)
        original = self.source_notes.get(index)
        return (
            self.text_section()
            + (f"# Reference Material:\n{references}\n\n" if references else "")
            + (f"# Original Presenter Note:\n{original}\n\n" if original else "")
            + (self._bridge_sections(index) if self.script is not None else "")
        )
