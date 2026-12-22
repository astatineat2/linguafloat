"""Serializable scan IR. All geometry uses PDF points from the page's top left."""
from __future__ import annotations

from base64 import b64decode, b64encode
from dataclasses import dataclass, field, fields
from io import BytesIO
from typing import Self

import numpy as np
from PIL import Image
import pymupdf as fitz


BBox = tuple[float, float, float, float]
BLOCK_KINDS = frozenset({
    "title", "heading", "paragraph", "toc_entry", "figure", "table", "table_plate",
    "display_equation", "caption", "footnote", "header_footer", "reference_block",
})


class _Record:
    """Keep field names in JSON, including the two base64-encoded PNG fields."""

    def to_dict(self) -> dict:
        def encode(value):
            if isinstance(value, bytes):
                return b64encode(value).decode("ascii")
            if isinstance(value, _Record):
                return value.to_dict()
            if isinstance(value, (tuple, list)):
                return [encode(v) for v in value]
            if isinstance(value, dict):
                return {k: encode(v) for k, v in value.items()}
            return value

        return {f.name: encode(getattr(self, f.name)) for f in fields(self)}


@dataclass
class InlineMathCrop(_Record):
    id: str
    box: BBox
    width_pt: float
    height_pt: float
    baseline_offset_pt: float
    png_bytes: bytes
    raw_ocr: str
    latex: str = ""
    confidence: float = 1.0
    source: str = "native_crop"

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        return cls(**{**data, "box": tuple(data["box"]),
                      "png_bytes": b64decode(data["png_bytes"], validate=True)})


@dataclass
class ScanBlock(_Record):
    id: str
    page_number: int
    column_index: int
    reading_order: int
    kind: str
    box: BBox
    source_text: str
    translated_text: str = ""
    inline_maths: list[InlineMathCrop] = field(default_factory=list)
    crop_png: bytes = b""
    font_size_pt: float = 9.5
    toc_page_num: str = ""
    toc_indent_level: int = 0
    preserved: bool = False
    evidence: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.kind not in BLOCK_KINDS:
            raise ValueError(f"Unknown scan block kind {self.kind!r}")

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        return cls(**{**data, "box": tuple(data["box"]),
                      "crop_png": b64decode(data.get("crop_png", ""), validate=True),
                      "inline_maths": [InlineMathCrop.from_dict(m) for m in data.get("inline_maths", ())]})


@dataclass
class ScanPageIR(_Record):
    page_number: int
    width: float
    height: float
    columns: list[BBox] = field(default_factory=list)
    blocks: list[ScanBlock] = field(default_factory=list)
    is_reference_only: bool = False
    diagnostics: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        return cls(**{**data, "columns": [tuple(b) for b in data.get("columns", ())],
                      "blocks": [ScanBlock.from_dict(b) for b in data.get("blocks", ())]})


def _raster(page, box: BBox, dpi: int, pad_pt: float, colorspace):
    clip = (fitz.Rect(box) + (-pad_pt, -pad_pt, pad_pt, pad_pt)) & page.rect
    if clip.is_empty or dpi <= 0:
        raise ValueError("Crop needs a positive resolution and nonempty page intersection")
    return page.get_pixmap(clip=clip, dpi=dpi, colorspace=colorspace, alpha=False)


def render_opaque_crop(page, box: BBox, *, dpi=250, pad_pt=1.0) -> bytes:
    """Preserve colour and the original paper in figures, equations and tables."""
    return _raster(page, box, dpi, pad_pt, fitz.csRGB).tobytes("png")


def render_transparent_crop(page, box: BBox, *, dpi=300, pad_pt=0.8) -> tuple[bytes, float, float]:
    """Extract black ink as coverage, avoiding a second white matte on antialiased edges."""
    pix = _raster(page, box, dpi, pad_pt, fitz.csGRAY)
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    paper = float(np.percentile(gray, 90))
    # A tightly bounded solid marker may have no visible paper inside its box.
    if paper < 100:
        paper = 255.
    coverage = np.clip((paper - 9 - gray.astype(np.float32)) / (.82 * paper), 0, 1)
    alpha = np.rint(255 * coverage * coverage * (3 - 2 * coverage)).astype(np.uint8)
    rows, cols = np.nonzero(alpha)
    if len(rows):
        # Keep one transparent pixel where available for resampling in the compositor.
        alpha = alpha[max(0, rows.min()-1):rows.max()+2, max(0, cols.min()-1):cols.max()+2]
    h, w = alpha.shape
    rgba = Image.new("RGBA", (w, h))
    rgba.putalpha(Image.fromarray(alpha))
    buf = BytesIO()
    rgba.save(buf, format="PNG", dpi=(dpi, dpi))
    return buf.getvalue(), w * 72 / dpi, h * 72 / dpi
