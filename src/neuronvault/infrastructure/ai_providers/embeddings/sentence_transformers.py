"""
NeuronVault — SentenceTransformers Embedding Provider
=======================================================
Wraps the ``sentence-transformers`` library to produce real semantic vectors.

Design:
- Model is loaded lazily on the first call, not at import time.
  This keeps application startup fast even when the library is installed.
- All model inference runs in a thread-pool executor so the asyncio event
  loop is never blocked (sentence-transformers is a synchronous library).
- Batching is configurable via EmbeddingSettings.batch_size.
- The model is loaded once and cached as an instance attribute — it is
  thread-safe for read-only inference (each call is independent).

Optional dependency:
    pip install "neuronvault[embeddings]"
    # or: pip install sentence-transformers>=3.3.0

If the library is not installed, importing this module succeeds but
instantiation raises ``ImportError`` with a clear installation hint.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from neuronvault.core.logging import get_logger

if TYPE_CHECKING:
    pass  # SentenceTransformer imported lazily below

logger = get_logger(__name__)

# Sentinel to detect whether the model has been loaded yet
_SENTINEL = object()


class SentenceTransformerEmbeddingProvider:
    """Real semantic embedding provider backed by sentence-transformers.

    Implements the IEmbeddingProvider Protocol (structural duck-typing).
    No ABC import required — the Protocol is satisfied by implementing the
    three required attributes: ``dimensions``, ``embed_query``, ``embed_documents``.

    Thread-safety:
        SentenceTransformer.encode() is safe to call from multiple threads
        simultaneously for inference.  We rely on this by using run_in_executor
        with the default ThreadPoolExecutor.
    """

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
        device: str = "cpu",
        batch_size: int = 32,
        cache_folder: str | None = None,
    ) -> None:
        self._model_name = model_name
        self._device = device
        self._batch_size = batch_size
        self._cache_folder = cache_folder
        # Lazy — loaded on first inference call
        self._model: object = _SENTINEL
        self._dims: int | None = None

    # ── IEmbeddingProvider protocol ───────────────────────────────────────────

    @property
    def dimensions(self) -> int:
        """Return embedding dimensionality, loading the model if necessary."""
        if self._dims is None:
            self._dims = self._get_model().get_sentence_embedding_dimension()
        return self._dims  # type: ignore[return-value]

    async def embed_query(self, text: str) -> list[float]:
        """Embed a single query string.

        Uses the same code-path as ``embed_documents`` for consistency.
        """
        results = await self.embed_documents([text])
        return results[0]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of document strings.

        Runs synchronous model inference in a thread-pool executor so the
        asyncio event loop is never blocked.

        Args:
            texts: Non-empty list of strings to embed.

        Returns:
            List of float vectors, one per input text, in the same order.
        """
        if not texts:
            return []

        model = self._get_model()
        batch_size = self._batch_size

        loop = asyncio.get_running_loop()

        def _encode() -> list[list[float]]:
            # sentence-transformers returns a numpy ndarray
            embeddings = model.encode(  # type: ignore[attr-defined]
                texts,
                batch_size=batch_size,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
            return embeddings.tolist()

        vectors: list[list[float]] = await loop.run_in_executor(None, _encode)
        logger.debug(
            "embedding.encoded",
            provider="sentence_transformers",
            model=self._model_name,
            num_texts=len(texts),
            dimensions=len(vectors[0]) if vectors else 0,
        )
        return vectors

    # ── Private helpers ───────────────────────────────────────────────────────

    def _get_model(self) -> object:
        """Return the loaded SentenceTransformer model (lazy initialisation)."""
        if self._model is _SENTINEL:
            try:
                from sentence_transformers import SentenceTransformer  # type: ignore[import]
            except ImportError as exc:
                raise ImportError(
                    "sentence-transformers is not installed. "
                    "Run: pip install 'neuronvault[embeddings]'  "
                    "or:  pip install sentence-transformers>=3.3.0"
                ) from exc

            logger.info(
                "embedding.loading_model",
                provider="sentence_transformers",
                model=self._model_name,
                device=self._device,
            )
            self._model = SentenceTransformer(
                self._model_name,
                device=self._device,
                cache_folder=self._cache_folder,
            )
            self._dims = self._model.get_sentence_embedding_dimension()  # type: ignore[attr-defined]
            logger.info(
                "embedding.model_ready",
                model=self._model_name,
                dimensions=self._dims,
            )

        return self._model
