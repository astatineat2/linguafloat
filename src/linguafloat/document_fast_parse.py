"""Exact, lossless fast-paths for BabelDOC 0.6.4 PDF content parsing.

1. Hybrid C-regex content-stream tokenizer for large streams (>= 16 KiB):
   Handles the common 99%+ tokens (numbers, /Names, standard content operators)
   in Python's C regex engine while delegating strings, arrays, dicts, inline
   images (BI), and unusual/composite tokens directly to BabelDOC's PdfTokenizer
   at the exact byte offset for bit-for-bit identical PdfOperation streams.
2. Dead-path elision in ActiveILCreater.project_native_curve:
   CurveRenderUnit uses pdf_original_path_primitive when op == 're', otherwise
   pdf_original_path when present, and only falls back to pdf_path if neither
   exists. Skipping redundant PdfPath allocation on dense vector plots cuts
   parse time and curve memory without changing a single output PDF byte.
"""
from __future__ import annotations

from contextlib import contextmanager
from itertools import batched
import re

# Matches whitespace/comments followed by one fast token:
#   group 'num': integer or float numeric token (exact match to _read_numeric_token)
#   group 'name': /PdfName token
#   group 'kw': plain alphabetic/star/quote content keyword (no digits, no delimiters)
#   group 'other': any complex token -> delegate to PdfTokenizer._next_token()
_FAST_TOKEN_RE = re.compile(
    rb"(?:[\x00\t\n\x0c\r ]+|%[^\r\n]*)*"
    rb"(?:"
    rb"(?P<num>[+-]?(?:\d+\.\d*|\.\d+|\d+))"
    rb"|/(?P<name>[^\x00\t\n\x0c\r ()<>[\]{}/%]*)"
    rb"|(?P<kw>[A-Za-z][A-Za-z*']*)"
    rb"|(?P<other>.)"
    rb")",
    re.DOTALL,
)

_FAST_STREAM_MIN_BYTES = 16384


def fast_tokenize_operations(
    data: bytes,
    *,
    recover_trailing_composites: bool = False,
):
    """Return the exact same list[PdfOperation] as babeldoc's tokenize_operations."""
    from babeldoc.format.pdf.new_parser.tokenizer import (
        CONTENT_KEYWORDS,
        PdfKeyword,
        PdfName,
        PdfOperation,
        ContentStreamTokenizer,
    )

    if len(data) < _FAST_STREAM_MIN_BYTES:
        return ContentStreamTokenizer(
            data,
            recover_trailing_composites=recover_trailing_composites,
        ).iter_operations()

    tok = ContentStreamTokenizer(
        data,
        recover_trailing_composites=recover_trailing_composites,
    )
    ops: list[PdfOperation] = []
    operands: list[object] = []
    match = _FAST_TOKEN_RE.match
    n = len(data)
    pos = 0
    int_fn = int
    float_fn = float
    op_cls = PdfOperation
    name_cls = PdfName
    kw_set = CONTENT_KEYWORDS

    while pos < n:
        if tok.pending_tokens:
            token = tok.pending_tokens.popleft()
            if isinstance(token, PdfKeyword):
                if token.value == "BI":
                    tok.pos = pos
                    inline_stream = tok._read_inline_image_stream()
                    pos = tok.pos
                    ops.append(op_cls(operands=[inline_stream], operator="INLINE_IMAGE"))
                    operands.clear()
                else:
                    ops.append(op_cls(operands=operands.copy(), operator=token.value))
                    operands.clear()
            else:
                operands.append(token)
            continue

        m = match(data, pos)
        if m is None:
            break

        num = m.group(1)
        if num is not None:
            pos = m.end()
            if b"." in num:
                operands.append(float_fn(num))
            else:
                operands.append(int_fn(num))
            continue

        name = m.group(2)
        if name is not None:
            pos = m.end()
            operands.append(name_cls(name.decode("latin-1")))
            continue

        kw_bytes = m.group(3)
        if kw_bytes is not None:
            end_pos = m.end()
            # Ensure keyword is delimited (not immediately followed by digits/non-delim,
            # e.g. 'f0' or 're100' which PdfTokenizer splits via _split_composite_keyword).
            if end_pos == n or data[end_pos] in b"\x00\t\n\x0c\r ()<>[]{}/%":
                kw = kw_bytes.decode("latin-1")
                if kw in kw_set and kw != "BI":
                    pos = end_pos
                    ops.append(op_cls(operands=operands.copy(), operator=kw))
                    operands.clear()
                    continue

        # Fallback to exact PdfTokenizer for strings, arrays, dicts, BI, booleans,
        # composite/malformed tokens, or delimiter recovery.
        tok.pos = m.start(4) if m.group(4) is not None else m.start(3)
        token = tok._next_token()
        pos = tok.pos
        if token is None:
            break
        if isinstance(token, PdfKeyword):
            if token.value == "BI":
                inline_stream = tok._read_inline_image_stream()
                pos = tok.pos
                ops.append(op_cls(operands=[inline_stream], operator="INLINE_IMAGE"))
                operands.clear()
            else:
                ops.append(op_cls(operands=operands.copy(), operator=token.value))
                operands.clear()
        else:
            operands.append(token)

    return ops


def fast_project_native_curve(self, curve) -> None:
    """Lossless ActiveILCreater.project_native_curve avoiding dead PdfPath builds."""
    if not self.enable_graphic_element_process:
        return
    from babeldoc.format.pdf.document_il import il_version_1

    bbox = il_version_1.Box(
        x=float(curve.bbox[0]),
        y=float(curve.bbox[1]),
        x2=float(curve.bbox[2]),
        y2=float(curve.bbox[3]),
    )
    curve_ctm = getattr(curve, "ctm", None)
    gs = self.create_graphic_state(
        curve.passthrough_instruction,
        include_clipping=True,
        target_ctm=curve_ctm,
        clip_paths=curve.clip_paths,
    )

    original_path_primitive = None
    prim = getattr(curve, "original_path_primitive", None)
    if prim is not None and prim[0] == "re":
        original_path_primitive = il_version_1.PdfOriginalPathPrimitive(
            op="re",
            args=[float(arg) for arg in prim[1]],
        )

    raw_path = getattr(curve, "raw_path", None)
    paths: list = []
    raw_pdf_paths: list | None = None

    if original_path_primitive is not None:
        # CurveRenderUnit renders directly from pdf_original_path_primitive;
        # keep empty lists so typesetting's list(curve.pdf_path) stays valid.
        raw_pdf_paths = []
    elif raw_path is not None:
        # CurveRenderUnit uses pdf_original_path exclusively when not None.
        pdf_path_cls = il_version_1.PdfPath
        orig_path_cls = il_version_1.PdfOriginalPath
        raw_pdf_paths = []
        append_raw = raw_pdf_paths.append
        for path in raw_path:
            op = path[0]
            if op == "h":
                append_raw(
                    orig_path_cls(
                        pdf_path=pdf_path_cls(x=0.0, y=0.0, op=op, has_xy=False)
                    )
                )
            else:
                for p in batched(path[1:-2], 2, strict=True):
                    append_raw(
                        orig_path_cls(
                            pdf_path=pdf_path_cls(
                                x=float(p[0]),
                                y=float(p[1]),
                                op="",
                                has_xy=True,
                            )
                        )
                    )
                append_raw(
                    orig_path_cls(
                        pdf_path=pdf_path_cls(
                            x=float(path[-2]),
                            y=float(path[-1]),
                            op=op,
                            has_xy=True,
                        )
                    )
                )
    else:
        pdf_path_cls = il_version_1.PdfPath
        append_path = paths.append
        for point in curve.original_path:
            op = point[0]
            if len(point) == 1:
                append_path(pdf_path_cls(op=op, x=None, y=None, has_xy=False))
                continue
            for p in point[1:-1]:
                append_path(pdf_path_cls(op="", x=p[0], y=p[1], has_xy=True))
            append_path(
                pdf_path_cls(op=op, x=point[-1][0], y=point[-1][1], has_xy=True)
            )

    curve_obj = il_version_1.PdfCurve(
        box=bbox,
        graphic_state=gs,
        pdf_path=paths,
        fill_background=curve.fill,
        stroke_path=curve.stroke,
        evenodd=curve.evenodd,
        debug_info="a",
        xobj_id=curve.xobj_id,
        render_order=curve.render_order,
        ctm=list(curve_ctm) if curve_ctm is not None else None,
        pdf_original_path=raw_pdf_paths,
        pdf_original_path_primitive=original_path_primitive,
    )
    self.current_page.pdf_curve.append(curve_obj)


@contextmanager
def fast_pdf_parsing():
    """Install exact fast content-stream tokenizer and curve projection."""
    from babeldoc.format.pdf.document_il.frontend.il_creater_active import ActiveILCreater
    from babeldoc.format.pdf.new_parser import page_api as page_api_mod
    from babeldoc.format.pdf.new_parser import page_content_execution as page_exec_mod
    from babeldoc.format.pdf.new_parser import tokenizer as tok_mod
    from babeldoc.format.pdf.new_parser import xobject_content_execution as xobj_mod

    orig_tok_ops = tok_mod.tokenize_operations
    orig_xobj_tok = xobj_mod.tokenize_content_stream
    orig_page_exec_tok = page_exec_mod.tokenize_content_stream
    orig_page_api_tok = page_api_mod.tokenize_content_stream
    orig_project = ActiveILCreater.project_native_curve
    tok_mod.tokenize_operations = fast_tokenize_operations
    xobj_mod.tokenize_content_stream = fast_tokenize_operations
    page_exec_mod.tokenize_content_stream = fast_tokenize_operations
    page_api_mod.tokenize_content_stream = fast_tokenize_operations
    ActiveILCreater.project_native_curve = fast_project_native_curve
    try:
        yield
    finally:
        tok_mod.tokenize_operations = orig_tok_ops
        xobj_mod.tokenize_content_stream = orig_xobj_tok
        page_exec_mod.tokenize_content_stream = orig_page_exec_tok
        page_api_mod.tokenize_content_stream = orig_page_api_tok
        ActiveILCreater.project_native_curve = orig_project
