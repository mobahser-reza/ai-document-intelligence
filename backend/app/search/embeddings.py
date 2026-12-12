"""Text embeddings for semantic search.

* fastembed (BAAI/bge-small-en-v1.5, ONNX, 384-d) - default; downloads the model once.
* hashing   - deterministic offline fallback (word + char n-gram feature hashing). Not truly
              semantic, but keeps search functional with no model download (used in tests).
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading

import numpy as np

from ..config import get_settings

log = logging.getLogger(__name__)


class HashingEmbedder:
    name = "hashing-v1"

    def __init__(self, dim: int):
        self.dim = dim

    def _features(self, text: str):
        t = text.lower()
        words = re.findall(r"[a-z0-9]+", t)
        for w in words:
            yield "w:" + w, 1.0
            if len(w) > 4:
                for i in range(len(w) - 3):  # char 4-grams give robustness to OCR noise / inflection
                    yield "c:" + w[i:i + 4], 0.3
        for a, b in zip(words, words[1:]):
            yield f"b:{a}_{b}", 0.6

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for r, text in enumerate(texts):
            for feat, wgt in self._features(text):
                h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
                out[r, h % self.dim] += wgt if (h >> 63) & 1 else -wgt
            n = np.linalg.norm(out[r])
            if n > 0:
                out[r] /= n
        return out


class FastEmbedder:
    def __init__(self, model: str, dim: int):
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model)
        self.name = model
        self.dim = dim
        self._lock = threading.Lock()

    def embed(self, texts: list[str]) -> np.ndarray:
        with self._lock:
            vecs = np.asarray(list(self._model.embed(texts, batch_size=32)), dtype=np.float32)
        if vecs.shape[1] != self.dim:
            raise ValueError(f"Embedding dim {vecs.shape[1]} != configured {self.dim}")
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1
        return vecs / norms


_embedder = None
_lock = threading.Lock()


def get_embedder():
    global _embedder
    with _lock:
        if _embedder is None:
            s = get_settings()
            if s.embedding_provider in ("auto", "fastembed"):
                try:
                    _embedder = FastEmbedder(s.embedding_model, s.embedding_dim)
                except Exception as exc:
                    if s.embedding_provider == "fastembed":
                        raise
                    log.warning("fastembed unavailable (%s); falling back to hashing embedder", exc)
            if _embedder is None:
                _embedder = HashingEmbedder(s.embedding_dim)
        return _embedder


def reset_embedder() -> None:  # used by tests
    global _embedder
    with _lock:
        _embedder = None
