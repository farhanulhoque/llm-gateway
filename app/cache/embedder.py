"""Embedders: turn text into a unit-length vector for similarity search.

HashEmbedder     - built in, zero dependencies, deterministic. It measures
                   *lexical* overlap (shared words and word pieces), so it finds
                   rephrasings that reuse the same vocabulary but not true
                   synonyms. Good for demos/tests and as a baseline.
ProviderEmbedder - a real embedding model reached through the gateway's own
                   routing (e.g. Ollama's nomic-embed-text). Use this for real
                   paraphrase recall.

Either way the embedding only *nominates* candidates. Whether a candidate may
be served is decided by the verification stages in semantic.py.
"""
from __future__ import annotations

import logging
import math
import re
import zlib
from collections import Counter
from typing import Awaitable, Callable, Protocol

import numpy as np

from ..observability import metrics

logger = logging.getLogger("gateway.embedder")

HASH_DIM = 512
_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an the is are was were be been am do does did of in on at to for with by from as and or "
    "it its this that these those i me my you your we our they their he she his her "
    "can could would should will shall may might must please tell give show explain describe "
    "what whats which who whom whose how hows about there here some any so just "
    "s t d ll re ve m".split()
)


def _stem(word: str) -> str:
    """Very light suffix stripping so plurals and tenses land on the same feature."""
    for suffix, replacement in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not word.endswith("ss"):
            return word[: len(word) - len(suffix)] + replacement
    return word


def hash_embed(text: str) -> np.ndarray:
    """Feature hashing ("the hashing trick") over words, bigrams and char trigrams."""
    words = _WORD.findall(text.lower())
    content = [_stem(w) for w in words if w not in _STOPWORDS] or words
    features: Counter[str] = Counter()
    for word in content:
        features["w:" + word] += 3.0
        padded = f"^{word}$"
        for i in range(len(padded) - 2):
            features["c:" + padded[i : i + 3]] += 0.5     # tolerates plural/tense changes
    for first, second in zip(content, content[1:]):
        features["b:" + first + " " + second] += 1.0      # a little word-order signal

    vector = np.zeros(HASH_DIM, dtype=np.float32)
    for feature, weight in features.items():
        digest = zlib.crc32(feature.encode("utf-8"))      # stable across runs, unlike hash()
        sign = 1.0 if (digest >> 31) & 1 else -1.0        # signed hashing reduces collision bias
        vector[digest % HASH_DIM] += sign * (1.0 + math.log(weight)) if weight >= 1 else sign * weight
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


class Embedder(Protocol):
    name: str

    async def embed(self, text: str) -> np.ndarray | None: ...


class HashEmbedder:
    name = "hash"

    async def embed(self, text: str) -> np.ndarray | None:
        # Runs inline on purpose. The rule is "never block the event loop with
        # heavy CPU work", but this takes ~40 microseconds for a typical prompt,
        # while handing it to a worker thread (asyncio.to_thread) costs ~180
        # microseconds of scheduling overhead - measured, see docs/LOAD_TESTING.md.
        # A real embedding model is different: it runs out of process (Ollama /
        # an API), so that path is network I/O and naturally asynchronous.
        return hash_embed(text)


EmbedFn = Callable[[str, list[str]], Awaitable[list[list[float]]]]


class ProviderEmbedder:
    def __init__(self, embed_fn: EmbedFn, model: str) -> None:
        self._embed = embed_fn
        self.model = model
        self.name = f"provider:{model}"

    async def embed(self, text: str) -> np.ndarray | None:
        try:
            vectors = await self._embed(self.model, [text])
            vector = np.asarray(vectors[0], dtype=np.float32)
        except Exception as exc:  # noqa: BLE001
            # The cache is an optimisation: if embedding fails, behave as a miss.
            metrics.EMBEDDER_ERRORS.inc()
            logger.warning("embedding failed, semantic cache skipped: %s", exc)
            return None
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm > 0 else None
