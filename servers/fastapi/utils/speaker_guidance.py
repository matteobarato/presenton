import re
from collections import Counter
from dataclasses import dataclass, field


MATERIAL_BUDGET = 12_000
PASSAGE_SIZE = 1_200
WORD = re.compile(r"[^\W\d_]{4,}")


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


@dataclass
class SpeakerGuidance:
    text: str
    material: list[dict[str, str]]
    source_notes: dict[int, str]
    _full_material: str = field(init=False, repr=False)
    _chunks: list[tuple[str, set[str]]] = field(init=False, repr=False)
    _frequency: Counter[str] = field(init=False, repr=False)

    def __post_init__(self):
        self._full_material = "\n\n".join(
            f"{item['name']}\n{item['text']}" for item in self.material
        )
        self._chunks = []
        self._frequency = Counter()
        if len(self._full_material) > MATERIAL_BUDGET:
            self._chunks = [
                (f"{item['name']}\n{passage}", _tokens(passage))
                for item in self.material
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

    def text_section(self) -> str:
        return f"# Speaker Guidance:\n{self.text}\n\n" if self.text else ""

    def slide_sections(self, index: int, slide_text: str) -> str:
        references = self.references_for(slide_text)
        original = self.source_notes.get(index)
        return (
            self.text_section()
            + (f"# Reference Material:\n{references}\n\n" if references else "")
            + (f"# Original Presenter Note:\n{original}\n\n" if original else "")
        )
