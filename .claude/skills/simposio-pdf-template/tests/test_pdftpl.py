"""Tests for pdftpl.py. Run with the FastAPI virtualenv from the repo root:

    servers/fastapi/.venv/bin/python -m pytest .claude/skills/simposio-pdf-template/tests -q

The fixture PDF is built by tests/fixtures/make_fixture_pdf.mjs (known palette, Lato).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import pdftpl  # noqa: E402

FIXTURE = HERE / "fixtures" / "brand.pdf"
KNOWN = {"background": "#F5F1E8", "ink": "#1B2A41", "accent": "#E4572E", "secondary": "#2A9D8F"}


def near(hex_a: str, hexes: list[str], tol: float = 5) -> bool:
    return any(pdftpl.delta_e(pdftpl.hex_rgb(hex_a), pdftpl.hex_rgb(h)) <= tol for h in hexes)


@pytest.fixture(scope="module")
def extracted(tmp_path_factory):
    out = tmp_path_factory.mktemp("extract")
    assert pdftpl.main(["extract", str(FIXTURE), "--out", str(out)]) == 0
    return out


def test_extract_pages_fonts_palette(extracted):
    pages = json.loads((extracted / "pages.json").read_text())
    style = json.loads((extracted / "style.json").read_text())
    assert len(pages) == 4
    assert all((extracted / "pages" / f"page-{i:02d}.png").exists() for i in range(1, 5))
    assert Image.open(extracted / "pages" / "page-01.png").size == (1280, 720)
    assert (extracted / "contact-sheet.png").exists()

    faces = {(f["family"], f["weight"]) for f in style["fonts"]}
    assert ("Lato", 700) in faces and ("Lato", 400) in faces
    assert all(f["vendored"].endswith("sans_serif/lato") for f in style["fonts"])
    by_face = {f["weight"]: f for f in style["fonts"]}
    assert max(by_face[700]["sizes_px"]) >= 44 and max(by_face[400]["sizes_px"]) <= 26  # per-face stats

    colours = [c["hex"] for c in style["palette"] + style["shape_fills"] + style["text_colors"]]
    for name, hx in KNOWN.items():
        assert near(hx, colours), f"{name} {hx} not found in {colours}"


def test_extract_geometry_in_stage_px(extracted):
    pages = json.loads((extracted / "pages.json").read_text())
    title = pages[0]["text_blocks"][0]
    assert title["text"].startswith("Northwind Field Report")
    x, y, w, h = title["bbox"]
    assert abs(x - 480) <= 4 and abs(y - 229) <= 12 and w > 400
    assert title["size_px"] == pytest.approx(64, abs=1)
    assert title["weight"] == 700
    band = next(s for s in pages[0]["shapes"] if s["fill"] == "#1B2A41")
    assert band["bbox"] == [0, 0, 420, 720]


def test_extract_groups_designs(extracted):
    groups = json.loads((extracted / "designs.json").read_text())
    by_page = {p: g["design"] for g in groups for p in g["pages"]}
    assert by_page[1] == by_page[4]
    assert len({by_page[1], by_page[2], by_page[3]}) == 3


def test_parse_font_names():
    f = pdftpl.parse_font("ABCDEF+OpenSans-SemiBoldItalic")
    assert (f["family"], f["weight"], f["italic"]) == ("Open Sans", 600, True)
    assert f["vendored"] and f["vendored"].endswith("opensans")
    assert pdftpl.parse_font("ArialMT")["vendored"].endswith("liberation")
    assert pdftpl.parse_font("Calibri-Bold")["vendored"].endswith("carlito")
    assert pdftpl.parse_font("SomeBrandFont-Regular")["vendored"] is None


def _slide(tmp: Path, name: str, bg: str, band: str) -> Path:
    im = Image.new("RGB", (1280, 720), bg)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 420, 720], fill=band)
    d.rectangle([480, 220, 1100, 300], fill="#1B2A41")
    p = tmp / name
    im.save(p)
    return p


def test_compare_identical_beats_recoloured(tmp_path):
    pages, renders, out = tmp_path / "pages", tmp_path / "renders", tmp_path / "cmp"
    pages.mkdir(), renders.mkdir()
    _slide(pages, "page-01.png", "#F5F1E8", "#1B2A41")
    _slide(renders, "same__sample.png", "#F5F1E8", "#1B2A41")
    _slide(renders, "recoloured__sample.png", "#FFFFFF", "#C0392B")
    (tmp_path / "map.json").write_text(json.dumps({"same": 1, "recoloured": 1, "gap_kpi": None}))
    rc = pdftpl.main(["compare", str(pages), str(renders), "--map", str(tmp_path / "map.json"), "--out", str(out)])
    assert rc == 0
    pairs = {p["layout"]: p for p in json.loads((out / "compare.json").read_text())["pairs"]}
    assert pairs["same"]["overall"] >= 99
    assert pairs["recoloured"]["overall"] < pairs["same"]["overall"] - 20
    assert (out / "same.png").exists() and (out / "compare-sheet.png").exists()
    assert json.loads((out / "compare.json").read_text())["gap_fill"] == ["gap_kpi"]


def test_compare_reports_missing_render(tmp_path):
    pages = tmp_path / "pages"
    pages.mkdir()
    _slide(pages, "page-01.png", "#F5F1E8", "#1B2A41")
    (tmp_path / "map.json").write_text(json.dumps({"ghost": 1}))
    rc = pdftpl.main(["compare", str(pages), str(tmp_path), "--map", str(tmp_path / "map.json"),
                      "--out", str(tmp_path / "cmp")])
    assert rc == 1


def _gate_files(tmp: Path, *, error=False, issue=False, score=4, unscored=False, metric=80.0):
    v = {"items": [{"level": "error", "layout": "cover", "message": "bad"}] if error else []}
    r = {"results": [{"layout": "cover", "variant": "sample", "issues": ["overflow: x"] if issue else []},
                     {"layout": "bullets", "variant": "sample", "issues": []}]}
    layouts = [{"layout": "cover", "scores": {"palette": score, "typography": 5}}]
    if not unscored:
        layouts.append({"layout": "bullets", "scores": {"palette": 5, "typography": 5}})
    s = {"round": 1, "layouts": layouts, "overall": {"scores": {"consistency": 5}}}
    c = {"pairs": [{"layout": "cover", "page": 1, "overall": metric}]}
    paths = []
    for name, data in (("v.json", v), ("r.json", r), ("s.json", s), ("c.json", c)):
        (tmp / name).write_text(json.dumps(data))
        paths.append(str(tmp / name))
    return ["gate", "--validate", paths[0], "--render", paths[1], "--scorecard", paths[2], "--compare", paths[3]]


@pytest.mark.parametrize("kwargs", [{"error": True}, {"issue": True}, {"score": 3}, {"unscored": True},
                                    {"metric": 40.0}])
def test_gate_fails(tmp_path, kwargs):
    assert pdftpl.main(_gate_files(tmp_path, **kwargs)) == 1


def test_gate_passes(tmp_path):
    assert pdftpl.main(_gate_files(tmp_path)) == 0
