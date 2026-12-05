from __future__ import annotations

import re

import snowballstemmer
from langchain_classic.retrievers import EnsembleRetriever
from langchain_community.retrievers import BM25Retriever
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

_TOKEN_RE = re.compile(r"\w+(?:[.,]\w+)*")
_CYRILLIC_RE = re.compile(r"[а-яё]")
_RU = snowballstemmer.stemmer("russian")
_EN = snowballstemmer.stemmer("english")


def russian_tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for token in _TOKEN_RE.findall(text.lower()):
        if any(ch.isdigit() for ch in token):
            tokens.append(token)
        elif _CYRILLIC_RE.search(token):
            tokens.append(_RU.stemWord(token))
        else:
            tokens.append(_EN.stemWord(token))
    return tokens


class _ScoredBM25Retriever(BM25Retriever):

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        tokens = self.preprocess_func(query)
        scores = self.vectorizer.get_scores(tokens)
        matched = [
            i
            for i, freqs in enumerate(self.vectorizer.doc_freqs)
            if any(t in freqs for t in tokens)
        ]
        matched.sort(key=lambda i: scores[i], reverse=True)  # при равных баллах сохраняется исходный порядок
        return [self.docs[i] for i in matched[: self.k]]


class _ChunkIdRetriever(BaseRetriever):

    inner: BaseRetriever

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        docs = self.inner.invoke(query)
        for doc in docs:
            doc.metadata.setdefault("chunk_id", doc.id or doc.page_content)
        return docs


class HybridRetriever(BaseRetriever):

    vector_retriever: BaseRetriever
    bm25_retriever: BaseRetriever
    bm25_weight: float
    k: int

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        ensemble = EnsembleRetriever(
            retrievers=[
                _ChunkIdRetriever(inner=self.bm25_retriever),
                _ChunkIdRetriever(inner=self.vector_retriever),
            ],
            weights=[self.bm25_weight, 1 - self.bm25_weight],
            id_key="chunk_id",
        )
        return ensemble.invoke(query)[: self.k]


def build_bm25(documents: list[Document], candidates: int) -> BM25Retriever | None:
    if not documents:
        return None
    return _ScoredBM25Retriever.from_documents(documents, preprocess_func=russian_tokenize, k=candidates)
