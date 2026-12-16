"""Centralized stable paragraph identity registry for layout/translation state."""
from __future__ import annotations

from collections.abc import MutableMapping, MutableSet
import itertools
import threading


_REGISTRY_EPOCH = itertools.count(1)


class ParagraphIdentityRegistry:
    """Assigns monotonic, collision-free identities decoupled from `id(obj)` reuse.

    Each registry instance owns a distinct epoch namespace (`r{epoch}_p{seq}`) so
    stamped attributes from a prior run can never collide with a new registry.
    Holds strong references to registered objects for the lifetime of a layout run.
    """

    def __init__(self, prefix: str = "p"):
        self._epoch = next(_REGISTRY_EPOCH)
        self._namespace = f"r{self._epoch}_{prefix}"
        self._lock = threading.RLock()
        self._seq = 0
        self._by_obj_id: dict[int, str] = {}
        self._parents: dict[str, str] = {}
        self._refs: list[object] = []

    def _stamp(self, obj: object, sid: str) -> None:
        try:
            setattr(obj, "_lf_stable_id", sid)
        except (AttributeError, TypeError):
            pass

    def _owns(self, sid: object) -> bool:
        return isinstance(sid, str) and sid.startswith(self._namespace)

    def _bind_locked(self, obj: object, sid: str) -> str:
        oid = id(obj)
        if oid not in self._by_obj_id:
            self._refs.append(obj)
        self._by_obj_id[oid] = sid
        self._stamp(obj, sid)
        return sid

    def get_or_create(self, paragraph: object) -> str:
        if self._owns(paragraph):
            return paragraph  # type: ignore[return-value]
        oid = id(paragraph)
        with self._lock:
            existing = self._by_obj_id.get(oid)
            if existing is not None:
                return existing
            stamped = getattr(paragraph, "_lf_stable_id", None)
            if self._owns(stamped):
                return self._bind_locked(paragraph, stamped)
            self._seq += 1
            sid = f"{self._namespace}{self._seq}"
            return self._bind_locked(paragraph, sid)

    def peek_key(self, key: object) -> str | int | None:
        """Read-only key lookup without mutating or registering unknown objects."""
        if self._owns(key):
            return key  # type: ignore[return-value]
        if isinstance(key, int):
            with self._lock:
                return self._by_obj_id.get(key, key)
        with self._lock:
            existing = self._by_obj_id.get(id(key))
            if existing is not None:
                return existing
            stamped = getattr(key, "_lf_stable_id", None)
            if self._owns(stamped):
                return stamped
            return None

    def resolve_key(self, key: object) -> str | int:
        """Resolve a StableId str, a paragraph object, or a legacy `id(p)` int."""
        if self._owns(key):
            return key  # type: ignore[return-value]
        if isinstance(key, int):
            with self._lock:
                return self._by_obj_id.get(key, key)
        return self.get_or_create(key)

    def inherit(self, source: object, target: object) -> str:
        """Bind a shallow/adapted copy `target` to the exact same logical ID as `source`."""
        sid = self.get_or_create(source)
        with self._lock:
            return self._bind_locked(target, sid)

    def derive(self, source: object, target: object, part_index: int) -> str:
        """Assign a deterministic child ID when splitting `source` into sub-paragraphs."""
        parent_sid = self.get_or_create(source)
        with self._lock:
            child_sid = f"{parent_sid}.{part_index}"
            if child_sid in self._parents and self._by_obj_id.get(id(target)) != child_sid:
                self._seq += 1
                child_sid = f"{parent_sid}.{part_index}_{self._seq}"
            self._parents[child_sid] = parent_sid
            return self._bind_locked(target, child_sid)

    def parent_of(self, sid: str) -> str | None:
        with self._lock:
            return self._parents.get(sid)


class ParagraphIdSet(MutableSet):
    """Thread-safe set backed by StableId; accepts paragraph objects and legacy `id(p)` ints."""

    def __init__(self, registry: ParagraphIdentityRegistry):
        self._registry = registry
        self._lock = threading.RLock()
        self._data: set[str | int] = set()

    def __contains__(self, value: object) -> bool:
        rk = self._registry.peek_key(value)
        if rk is None:
            return False
        with self._lock:
            return rk in self._data

    def __iter__(self):
        with self._lock:
            return iter(list(self._data))

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def add(self, value: object) -> None:
        rk = self._registry.resolve_key(value)
        with self._lock:
            self._data.add(rk)

    def discard(self, value: object) -> None:
        rk = self._registry.peek_key(value)
        if rk is None:
            return
        with self._lock:
            self._data.discard(rk)


class ParagraphIdMap(MutableMapping):
    """Thread-safe mapping backed by StableId; read-only `.get()` never triggers default_factory."""

    def __init__(self, registry: ParagraphIdentityRegistry, default_factory=None):
        self._registry = registry
        self._default_factory = default_factory
        self._lock = threading.RLock()
        self._data: dict[str | int, object] = {}

    def get(self, key: object, default=None):
        rk = self._registry.peek_key(key)
        if rk is None:
            return default
        with self._lock:
            return self._data.get(rk, default)

    def __getitem__(self, key: object):
        rk = self._registry.resolve_key(key)
        with self._lock:
            if rk not in self._data and self._default_factory is not None:
                self._data[rk] = self._default_factory()
            return self._data[rk]

    def __setitem__(self, key: object, value: object) -> None:
        rk = self._registry.resolve_key(key)
        with self._lock:
            self._data[rk] = value

    def __delitem__(self, key: object) -> None:
        rk = self._registry.peek_key(key)
        if rk is None:
            raise KeyError(key)
        with self._lock:
            del self._data[rk]

    def __iter__(self):
        with self._lock:
            return iter(list(self._data))

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def __contains__(self, key: object) -> bool:
        rk = self._registry.peek_key(key)
        if rk is None:
            return False
        with self._lock:
            return rk in self._data
