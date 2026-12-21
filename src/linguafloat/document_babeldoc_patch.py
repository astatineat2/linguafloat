"""Transactional, rollback-safe monkey-patch manager for BabelDOC adapters."""
from __future__ import annotations

from dataclasses import dataclass
import threading


_MISSING = object()
_PATCH_LOCK = threading.RLock()


@dataclass(frozen=True)
class PatchSpec:
    target: object
    attr: str
    replacement: object
    require_existing: bool = True
    description: str = ""


class BabelDocPatchTransaction:
    """Apply a batch of attribute patches atomically and restore them in reverse order.

    If any patch fails (e.g., missing attribute due to upstream version drift),
    all previously applied patches in this transaction are rolled back immediately.
    """

    def __init__(self, specs: list[PatchSpec] | tuple[PatchSpec, ...] = ()):
        self._specs: list[PatchSpec] = list(specs)
        self._applied: list[tuple[object, str, object]] = []
        self._originals: dict[tuple[int, str], object] = {}
        self._active = False

    def add(self, target: object, attr: str, replacement: object, *, require_existing: bool = True, description: str = "") -> "BabelDocPatchTransaction":
        self._specs.append(PatchSpec(target, attr, replacement, require_existing=require_existing, description=description))
        return self

    def original(self, target: object, attr: str):
        val = self._originals.get((id(target), attr), _MISSING)
        return None if val is _MISSING else val

    def apply(self) -> "BabelDocPatchTransaction":
        with _PATCH_LOCK:
            if self._active:
                raise RuntimeError("BabelDocPatchTransaction is already active")
            try:
                for spec in self._specs:
                    if spec.require_existing and not hasattr(spec.target, spec.attr):
                        raise AttributeError(
                            f"BabelDOC contract broken: {spec.target!r} has no attribute {spec.attr!r}"
                        )
                    raw = getattr(spec.target, "__dict__", {}).get(spec.attr, _MISSING)
                    resolved = getattr(spec.target, spec.attr, _MISSING)
                    self._originals[(id(spec.target), spec.attr)] = resolved
                    setattr(spec.target, spec.attr, spec.replacement)
                    self._applied.append((spec.target, spec.attr, raw))
                self._active = True
                return self
            except Exception:
                self._rollback_locked()
                raise

    def _rollback_locked(self) -> None:
        while self._applied:
            target, attr, raw = self._applied.pop()
            if raw is _MISSING:
                try:
                    delattr(target, attr)
                except AttributeError:
                    pass
            else:
                setattr(target, attr, raw)
        self._active = False

    def restore(self) -> None:
        with _PATCH_LOCK:
            self._rollback_locked()

    def __enter__(self) -> "BabelDocPatchTransaction":
        return self.apply()

    def __exit__(self, *_exc) -> None:
        self.restore()


MAX_CMAP_RANGE_SPAN = 65536


def add_cmap_range_guards(tx: BabelDocPatchTransaction, max_span: int = MAX_CMAP_RANGE_SPAN) -> BabelDocPatchTransaction:
    """Backport GHSA-m8gf-v64p-gfmg bounds checks onto BabelDOC 0.6.2 CMap parsers.

    Prevents crafted or corrupt PDFs with huge cidrange/bfrange spans (e.g.
    <00000000> <FFFFFFFF>) from triggering unbounded memory/CPU exhaustion.
    """
    import struct
    from babeldoc.format.pdf.new_parser.runtime import to_unicode_parser_runtime as tup
    from babeldoc.format.pdf.babelpdf import cmap as bcmap

    def _safe_cidrange(unicode_map: object, stack: list[object]) -> None:
        for start_byte, end_byte, cid in tup._chop(3, stack):
            if not isinstance(start_byte, bytes | bytearray) or not isinstance(end_byte, bytes | bytearray):
                continue
            if not isinstance(cid, int) or len(start_byte) != len(end_byte):
                continue
            start_prefix, end_prefix = bytes(start_byte[:-4]), bytes(end_byte[:-4])
            if start_prefix != end_prefix:
                continue
            start_var, end_var = bytes(start_byte[-4:]), bytes(end_byte[-4:])
            if not start_var:
                continue
            start, end = tup._nunpack(start_var), tup._nunpack(end_var)
            if end < start or (end - start + 1) > max_span:
                continue
            value_len = len(start_var)
            for index in range(end - start + 1):
                value = start_prefix + struct.pack(">L", start + index)[-value_len:]
                unicode_map.add_cid2unichr(cid + index, value)

    def _safe_bfrange(unicode_map: object, stack: list[object]) -> None:
        for start_byte, end_byte, code in tup._chop(3, stack):
            if not isinstance(start_byte, bytes | bytearray) or not isinstance(end_byte, bytes | bytearray):
                continue
            if len(start_byte) != len(end_byte):
                continue
            start, end = tup._nunpack(bytes(start_byte)), tup._nunpack(bytes(end_byte))
            if end < start:
                continue
            if isinstance(code, list):
                for cid, unicode_value in zip(range(start, min(end + 1, start + max_span)), code, strict=False):
                    unicode_map.add_cid2unichr(cid, unicode_value)
                continue
            if not isinstance(code, bytes | bytearray) or not code or (end - start + 1) > max_span:
                continue
            code = bytes(code)
            value = code[-4:]
            base = tup._nunpack(value)
            prefix = code[:-4]
            value_len = len(value)
            for index in range(end - start + 1):
                mapped = prefix + struct.pack(">L", base + index)[-value_len:]
                unicode_map.add_cid2unichr(start + index, mapped)

    orig_propagation = bcmap.propagation

    def _safe_propagation(r, c):
        bounded = []
        for one_r in r:
            val_l, len_l = bcmap.parse_blob_value(one_r[0])
            val_r, len_r = bcmap.parse_blob_value(one_r[1])
            if len_l != len_r or val_r < val_l or (val_r - val_l + 1) > max_span:
                continue
            bounded.append(one_r)
        return orig_propagation(bounded, c)

    tx.add(tup, "_apply_cidrange", _safe_cidrange, description="Bound cidrange span (GHSA-m8gf-v64p-gfmg)")
    tx.add(tup, "_apply_bfrange", _safe_bfrange, description="Bound bfrange span (GHSA-m8gf-v64p-gfmg)")
    tx.add(bcmap, "propagation", _safe_propagation, description="Bound legacy CMap range span (GHSA-m8gf-v64p-gfmg)")
    return tx


_LATIN_DIACRITIC_BASES = {
    "\u00a8": frozenset("aeiouyAEIOUY\u0131"),
    "\u00b4": frozenset("aeiouycnszAEIOUYC\u0131"),
    "\u00b8": frozenset("cCsS"),
}


def add_diacritic_formula_guards(tx: BabelDocPatchTransaction) -> BabelDocPatchTransaction:
    """Keep LaTeX overprinted Latin spacing diacritics (¨ ´ ¸) in prose ONLY when overprinting a prose letter.

    Preserves math accents such as \\ddot{x} where the following base character is classified as formula.
    """
    from babeldoc.format.pdf.document_il.midend import styles_and_formulas as saf

    orig_classify = saf.StylesAndFormulas._classify_characters_in_composition

    def _safe_classify(self, composition, formula_font_ids, first_is_bullet_so_far, line_index):
        tagged_chars, first_is_bullet = orig_classify(
            self, composition, formula_font_ids, first_is_bullet_so_far, line_index
        )
        if not tagged_chars:
            return tagged_chars, first_is_bullet
        for i in range(len(tagged_chars) - 1):
            ch, is_formula, is_corner_mark = tagged_chars[i]
            if not is_formula or is_corner_mark:
                continue
            u = ch.char_unicode or ""
            bases = _LATIN_DIACRITIC_BASES.get(u)
            if not bases:
                continue
            if getattr(ch, "formula_layout_id", None):
                continue
            style = getattr(ch, "pdf_style", None)
            if style is not None and style.font_id in formula_font_ids:
                continue
            nxt, nxt_is_formula, _nxt_corner = tagged_chars[i + 1]
            if nxt_is_formula or (nxt.char_unicode or "") not in bases:
                continue
            cb, nb = getattr(ch, "box", None), getattr(nxt, "box", None)
            if cb is None or nb is None:
                continue
            nw = max(1.0, nb.x2 - nb.x)
            cx, nx = (cb.x + cb.x2) / 2, (nb.x + nb.x2) / 2
            cy, ny = (cb.y + cb.y2) / 2, (nb.y + nb.y2) / 2
            fsize = (style.font_size if style and style.font_size else 9.0)
            if abs(cx - nx) <= max(2.5, nw * 0.75) and abs(cy - ny) <= fsize * 1.2:
                tagged_chars[i] = (ch, False, False)
        return tagged_chars, first_is_bullet

    tx.add(
        saf.StylesAndFormulas,
        "_classify_characters_in_composition",
        _safe_classify,
        description="Keep Latin spacing diacritics in prose when paired with a non-formula letter",
    )
    return tx
