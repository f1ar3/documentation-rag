from __future__ import annotations

import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from chromadb.config import Settings as ChromaSettings
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from app.rag.citations import Source
from app.rag.retriever import HybridRetriever, RussianTokenizer, ScoredBM25Retriever


@dataclass(frozen=True)
class DocumentInfo:
    name: str
    chunks: int


@dataclass(frozen=True)
class SearchHit:
    source: str
    page: int | None
    section: str | None
    text: str

    @classmethod
    def from_chunk(cls, chunk: Document) -> SearchHit:
        return cls(
            source=chunk.metadata["source"],
            page=chunk.metadata.get("page") or None,
            section=chunk.metadata.get("section") or None,
            text=chunk.page_content,
        )

    def to_source(self) -> Source:
        return {"source": self.source, "page": self.page, "section": self.section}


class DocumentStore:
    def __init__(
        self,
        persist_dir: Path,
        embeddings: Embeddings,
        collection: str = "regulations",
        *,
        candidates: int = 10,
        bm25_weight: float = 0.5,
        tokenizer: RussianTokenizer | None = None,
    ):
        self._candidates = candidates
        self._bm25_weight = bm25_weight
        self._tokenizer = tokenizer or RussianTokenizer()
        self._lock = threading.Lock()
        self._chroma = Chroma(
            collection_name=collection,
            embedding_function=embeddings,
            persist_directory=str(persist_dir),
            client_settings=ChromaSettings(
                anonymized_telemetry=False,
                is_persistent=True,
                persist_directory=str(persist_dir),
            ),
        )
        self._bm25: ScoredBM25Retriever | None = None
        self._rebuild_bm25()

    def add(self, source_name: str, chunks: list[Document]) -> int:
        if not chunks:
            self.delete(source_name)
            return 0
        prepared = [self._prepare_chunk(source_name, chunk) for chunk in chunks]
        chunk_ids = [chunk.metadata["chunk_id"] for chunk in prepared]
        self._chroma.add_documents(prepared, ids=chunk_ids)
        stale_ids = set(self._chunk_ids(source_name)) - set(chunk_ids)
        if stale_ids:
            self._chroma.delete(ids=list(stale_ids))
        self._rebuild_bm25()
        return len(prepared)

    def list_documents(self) -> list[DocumentInfo]:
        metadatas = self._chroma.get(include=["metadatas"])["metadatas"] or []
        counts = Counter(metadata["source"] for metadata in metadatas)
        return [DocumentInfo(name, counts[name]) for name in sorted(counts)]

    def delete(self, source_name: str) -> bool:
        chunk_ids = self._chunk_ids(source_name)
        if not chunk_ids:
            return False
        self._chroma.delete(ids=chunk_ids)
        self._rebuild_bm25()
        return True

    def search(self, query: str, limit: int) -> list[SearchHit]:
        bm25 = self._bm25
        if bm25 is None:
            return []
        retriever = HybridRetriever(
            vector_retriever=self._chroma.as_retriever(search_kwargs={"k": self._candidates}),
            bm25_retriever=bm25,
            bm25_weight=self._bm25_weight,
            limit=limit,
        )
        return [SearchHit.from_chunk(chunk) for chunk in retriever.invoke(query)]

    @staticmethod
    def _prepare_chunk(source_name: str, chunk: Document) -> Document:
        metadata = dict(chunk.metadata)
        metadata["source"] = source_name
        metadata["page"] = metadata.get("page") or 0
        metadata["section"] = metadata.get("section") or ""
        metadata["chunk_id"] = f"{source_name}::{metadata['chunk_index']}"
        return Document(page_content=chunk.page_content, metadata=metadata)

    def _chunk_ids(self, source_name: str) -> list[str]:
        return self._chroma.get(where={"source": source_name}, include=[])["ids"]

    def _rebuild_bm25(self) -> None:
        with self._lock:
            stored = self._chroma.get(include=["documents", "metadatas"])
            chunks = [
                Document(page_content=text, metadata={**metadata, "chunk_id": chunk_id})
                for chunk_id, text, metadata in zip(
                    stored["ids"], stored["documents"] or [], stored["metadatas"] or [], strict=False
                )
            ]
            self._bm25 = ScoredBM25Retriever.build(chunks, self._tokenizer, self._candidates) if chunks else None
