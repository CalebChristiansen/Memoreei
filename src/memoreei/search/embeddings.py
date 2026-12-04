from __future__ import annotations

import asyncio
import os
import threading
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

# The model reads 512 tokens (about 2,000 characters) and drops the rest, but its tokenizer
# reads all of it first: a long email is cut here, which changes nothing it sees.
MAX_CHARS = 4000
# One run of the model works on its batch at the length of the longest text in it, and
# its working memory grows with batch size × length². A hundred chat messages is a few
# MB; a hundred long emails was 2 GB, kept by the model afterwards, which a 4 GB Mac
# can't spare. So a batch holds as much text as four long emails, or 64 short messages,
# and costs about 130 MB whatever comes in. Short texts are no slower for it.
BATCH_CHARS = 4 * 2048
BATCH_MAX = 64


def _batches(texts: list[str]) -> list[list[str]]:
    """Consecutive runs of texts (order kept) within BATCH_CHARS and BATCH_MAX."""
    out: list[list[str]] = []
    batch: list[str] = []
    size = 0
    for text in texts:
        cost = max(min(len(text), 2048), 64)
        if batch and (size + cost > BATCH_CHARS or len(batch) >= BATCH_MAX):
            out.append(batch)
            batch, size = [], 0
        batch.append(text)
        size += cost
    if batch:
        out.append(batch)
    return out


def embed_threads() -> int:
    """How many cores the model may use: half of them (MEMOREEI_EMBED_THREADS to change
    it), so a first sync of a big mailbox leaves the computer usable."""
    try:
        wanted = int(os.environ.get("MEMOREEI_EMBED_THREADS", "0"))
    except ValueError:
        wanted = 0
    return wanted if wanted > 0 else max(1, (os.cpu_count() or 2) // 2)


class EmbeddingProvider(ABC):
    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts. Returns list of embedding vectors."""
        ...

    @abstractmethod
    async def embed_query(self, text: str) -> list[float]:
        """Embed a single query string."""
        ...

    @property
    @abstractmethod
    def dimension(self) -> int:
        """Embedding vector dimension."""
        ...

    async def warm(self) -> None:
        """Get ready to embed, so the first query doesn't pay for it. Optional."""


class FastEmbedProvider(EmbeddingProvider):
    """Local ONNX embeddings via fastembed. No API key required."""

    MODEL_NAME = "BAAI/bge-small-en-v1.5"
    _DIMENSION = 384

    def __init__(self) -> None:
        self._model: "fastembed.TextEmbedding | None" = None  # type: ignore[name-defined]
        self._loading = threading.Lock()

    def _get_model(self) -> "fastembed.TextEmbedding":  # type: ignore[name-defined]
        with self._loading:
            if self._model is None:
                from fastembed import TextEmbedding  # type: ignore[import]

                from memoreei.config import model_cache_dir

                cache_dir = str(model_cache_dir())
                try:
                    # Without this, every load asks Hugging Face about a model already on
                    # disk: seconds, or a hang when the network is down.
                    self._model = TextEmbedding(model_name=self.MODEL_NAME, cache_dir=cache_dir,
                                                threads=embed_threads(), local_files_only=True)
                except Exception:
                    self._model = TextEmbedding(model_name=self.MODEL_NAME, cache_dir=cache_dir,
                                                threads=embed_threads())
            return self._model

    async def warm(self) -> None:
        await asyncio.to_thread(self._get_model)

    async def embed(self, texts: list[str]) -> list[list[float]]:
        def run() -> list[list[float]]:
            model = self._get_model()
            out: list[list[float]] = []
            for batch in _batches([t[:MAX_CHARS] for t in texts]):
                out.extend(emb.tolist() for emb in model.embed(batch, batch_size=len(batch)))
            return out

        return await asyncio.to_thread(run)

    async def embed_query(self, text: str) -> list[float]:
        results = await self.embed([text])
        return results[0]

    @property
    def dimension(self) -> int:
        return self._DIMENSION


class OpenAIProvider(EmbeddingProvider):
    """OpenAI text-embedding-3-small. Requires OPENAI_API_KEY."""

    MODEL_NAME = "text-embedding-3-small"
    _DIMENSION = 1536
    BATCH_SIZE = 50

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        if not self._api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAIProvider")
        self._client: "openai.AsyncOpenAI | None" = None  # type: ignore[name-defined]

    def _get_client(self) -> "openai.AsyncOpenAI":  # type: ignore[name-defined]
        if self._client is None:
            import openai  # type: ignore[import]
            self._client = openai.AsyncOpenAI(api_key=self._api_key)
        return self._client

    async def embed(self, texts: list[str]) -> list[list[float]]:
        client = self._get_client()
        results: list[list[float]] = []
        for i in range(0, len(texts), self.BATCH_SIZE):
            batch = texts[i : i + self.BATCH_SIZE]
            response = await client.embeddings.create(model=self.MODEL_NAME, input=batch)
            results.extend([item.embedding for item in response.data])
        return results

    async def embed_query(self, text: str) -> list[float]:
        results = await self.embed([text])
        return results[0]

    @property
    def dimension(self) -> int:
        return self._DIMENSION


def get_provider() -> EmbeddingProvider:
    """Return the configured embedding provider based on env vars."""
    provider_name = os.environ.get("EMBEDDING_PROVIDER", "fastembed").lower()
    if provider_name == "openai":
        return OpenAIProvider()
    return FastEmbedProvider()
