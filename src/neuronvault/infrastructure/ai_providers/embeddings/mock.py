"""
NeuronVault — Mock Embedding Provider
========================================
Deterministic mock embeddings for stable testing and early development.
"""

from __future__ import annotations

import hashlib

from neuronvault.domain.interfaces.search import IEmbeddingProvider


class MockEmbeddingProvider(IEmbeddingProvider):
    """Generates deterministic pseudo-embeddings based on text hashes."""

    def __init__(self, dimension: int = 1536) -> None:
        self._dim = dimension

    @property
    def dimensions(self) -> int:
        return self._dim

    def _pseudo_vector(self, text: str) -> list[float]:
        """Generate a deterministic pseudo-random vector from text."""
        h = hashlib.sha256(text.encode("utf-8")).digest()
        
        # Expand the hash to the desired dimension by cycling
        vec = []
        for i in range(self._dim):
            # Normalise a byte to roughly [-1.0, 1.0]
            val = (h[i % len(h)] / 127.5) - 1.0
            vec.append(val)
            
        return vec

    async def embed_query(self, text: str) -> list[float]:
        return self._pseudo_vector(text)

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._pseudo_vector(t) for t in texts]
