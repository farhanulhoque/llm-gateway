"""In-process vector index for the semantic cache.

Entries are partitioned into *namespaces*. A namespace is the hash of
everything about a request except the final user message: tenant, model,
sampling parameters, system prompt and the whole prior conversation. Two
requests are only ever compared when all of that is byte-identical, so the
similarity search has exactly one degree of freedom - the wording of the last
user turn.

Search is exact brute force: one matrix-vector product per lookup (cosine
similarity of unit vectors is just a dot product). That is well under a
millisecond for the few thousand entries a namespace is capped at. Swap in an ANN index such as
HNSW only when a namespace needs hundreds of thousands of entries.

The index lives in this process: it is lost on restart and not shared between
instances. The exact-match layer (in Redis) does not have that limitation. See
docs/SEMANTIC_CACHE.md for the upgrade path.
"""
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable

import numpy as np


@dataclass
class SemanticEntry:
    query: str
    payload: str            # JSON-encoded cached response
    expires_at: float


class _Namespace:
    """Vectors live in one pre-allocated matrix that is filled in place.

    When full it becomes a ring buffer: the oldest entry is overwritten. No
    per-insert copying, so inserts stay O(dim) however large the namespace is.
    """

    def __init__(self, dim: int, capacity: int) -> None:
        self.dim = dim
        self.capacity = capacity
        self.matrix = np.zeros((min(capacity, 64), dim), dtype=np.float32)
        self.entries: list[SemanticEntry | None] = []
        self._next = 0

    def add(self, vector: np.ndarray, entry: SemanticEntry) -> None:
        size = len(self.entries)
        if size < self.capacity:
            if size == self.matrix.shape[0]:      # grow geometrically up to capacity
                grown = np.zeros((min(self.capacity, size * 2), self.dim), dtype=np.float32)
                grown[:size] = self.matrix
                self.matrix = grown
            self.matrix[size] = vector
            self.entries.append(entry)
        else:
            self.matrix[self._next] = vector
            self.entries[self._next] = entry
            self._next = (self._next + 1) % self.capacity

    def search(
        self, vector: np.ndarray, top_k: int, threshold: float, now: float
    ) -> tuple[list[tuple[SemanticEntry, float]], float | None]:
        """Return (verified-eligible candidates best-first, best similarity seen)."""
        size = len(self.entries)
        if size == 0:
            return [], None
        similarities = self.matrix[:size] @ vector
        best = float(similarities.max())
        # Usually nothing clears the threshold, so only sort the few that do.
        above = np.flatnonzero(similarities >= threshold)
        hits: list[tuple[SemanticEntry, float]] = []
        for index in above[np.argsort(-similarities[above])]:
            if len(hits) >= top_k:
                break
            entry = self.entries[int(index)]
            if entry is None:
                continue
            if entry.expires_at <= now:           # expire lazily, when we trip over it
                self.entries[int(index)] = None
                self.matrix[int(index)] = 0.0
                continue
            hits.append((entry, float(similarities[index])))
        return hits, best

    def live(self) -> int:
        return sum(entry is not None for entry in self.entries)


class SemanticIndex:
    def __init__(
        self,
        *,
        max_entries_per_namespace: int = 2000,
        max_namespaces: int = 5000,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.max_entries = max_entries_per_namespace
        self.max_namespaces = max_namespaces
        self._clock = clock
        self._namespaces: OrderedDict[str, _Namespace] = OrderedDict()

    def add(self, namespace: str, query: str, vector: np.ndarray, payload: str, ttl: float) -> None:
        ns = self._namespaces.get(namespace)
        if ns is None or ns.dim != vector.shape[0]:   # new, or the embedder changed
            ns = self._namespaces[namespace] = _Namespace(vector.shape[0], self.max_entries)
            while len(self._namespaces) > self.max_namespaces:
                self._namespaces.popitem(last=False)  # drop the least recently used namespace
        self._namespaces.move_to_end(namespace)
        ns.add(vector, SemanticEntry(query, payload, self._clock() + ttl))

    def search(
        self, namespace: str, vector: np.ndarray, *, top_k: int, threshold: float
    ) -> tuple[list[tuple[SemanticEntry, float]], float | None]:
        ns = self._namespaces.get(namespace)
        if ns is None or ns.dim != vector.shape[0]:
            return [], None
        self._namespaces.move_to_end(namespace)
        return ns.search(vector, top_k, threshold, self._clock())

    def stats(self) -> dict[str, int]:
        return {
            "namespaces": len(self._namespaces),
            "entries": sum(ns.live() for ns in self._namespaces.values()),
        }

    def clear(self) -> None:
        self._namespaces.clear()
