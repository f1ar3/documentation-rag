from __future__ import annotations

import re
from typing import cast

import snowballstemmer
from langchain_classic.retrievers import EnsembleRetriever
from langchain_community.retrievers import BM25Retriever
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever


class RussianTokenizer:
    _TOKEN_RE = re.compile(r"\w+(?:[.,]\w+)*")
    _CYRILLIC_RE = re.compile(r"[а-яё]")

    def __init__(self) -> None:
        self._russian_stemmer = snowballstemmer.stemmer("russian")
        self._english_stemmer = snowballstemmer.stemmer("english")

    def __call__(self, text: str) -> list[str]:
        return [self._normalize(token) for token in self._TOKEN_RE.findall(text.lower())]

    def _normalize(self, token: str) -> str:
        if any(character.isdigit() for character in token):
            return token
        if self._CYRILLIC_RE.search(token):
            return self._russian_stemmer.stemWord(token)
        return self._english_stemmer.stemWord(token)


class ScoredBM25Retriever(BM25Retriever):
    @classmethod
    def build(cls, chunks: list[Document], tokenizer: RussianTokenizer, candidates: int) -> ScoredBM25Retriever:
        return cast(ScoredBM25Retriever, cls.from_documents(chunks, preprocess_func=tokenizer, k=candidates))

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        query_tokens = self.preprocess_func(query)
        scores = self.vectorizer.get_scores(query_tokens)
        matched = [
            index
            for index, frequencies in enumerate(self.vectorizer.doc_freqs)
            if any(token in frequencies for token in query_tokens)
        ]
        matched.sort(key=lambda index: scores[index], reverse=True)
        return [self.docs[index] for index in matched[: self.k]]


class ChunkIdRetriever(BaseRetriever):
    inner: BaseRetriever

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        chunks = self.inner.invoke(query)
        for chunk in chunks:
            chunk.metadata.setdefault("chunk_id", chunk.id or chunk.page_content)
        return chunks


class HybridRetriever(BaseRetriever):
    vector_retriever: BaseRetriever
    bm25_retriever: BaseRetriever
    bm25_weight: float
    limit: int

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        ensemble = EnsembleRetriever(
            retrievers=[
                ChunkIdRetriever(inner=self.bm25_retriever),
                ChunkIdRetriever(inner=self.vector_retriever),
            ],
            weights=[self.bm25_weight, 1 - self.bm25_weight],
            id_key="chunk_id",
        )
        return ensemble.invoke(query)[: self.limit]
