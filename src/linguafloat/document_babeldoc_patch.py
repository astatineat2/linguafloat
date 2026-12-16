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
