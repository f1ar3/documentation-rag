from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import SecretStr

from app.core.config import Settings
from app.core.errors import LlmErrorClassifier
from app.rag.agent import DocumentSearchTools, RagAgent
from app.rag.citations import CitationVerifier
from app.rag.ingestion import IngestionPipeline
from app.rag.vectorstore import DocumentStore
from app.services.chat import ChatService
from app.services.documents import DocumentService


@dataclass(frozen=True)
class Services:
    store: DocumentStore
    documents: DocumentService
    chat: ChatService


class AppContainer:
    def __init__(
        self,
        settings: Settings,
        *,
        embeddings: Embeddings | None = None,
        chat_model: BaseChatModel | None = None,
    ):
        self.settings = settings
        self.error_classifier = LlmErrorClassifier()
        self._embeddings = embeddings
        self._chat_model = chat_model
        if settings.google_api_key:
            self._create_missing_models(SecretStr(settings.google_api_key))
        self.services: Services | None = None

    @property
    def configured(self) -> bool:
        return self._embeddings is not None and self._chat_model is not None

    def prepare_directories(self) -> None:
        for directory in (self.settings.data_dir, self.settings.uploads_dir, self.settings.chroma_dir):
            directory.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        if self._embeddings is None or self._chat_model is None:
            yield
            return
        store = DocumentStore(
            self.settings.chroma_dir,
            self._embeddings,
            candidates=self.settings.retrieval_candidates,
            bm25_weight=self.settings.bm25_weight,
        )
        pipeline = IngestionPipeline.create(self.settings.chunk_size, self.settings.chunk_overlap)
        async with AsyncSqliteSaver.from_conn_string(str(self.settings.checkpoints_path)) as checkpointer:
            tools = DocumentSearchTools(store, self.settings.search_k)
            agent = RagAgent.create(self._chat_model, tools, checkpointer)
            self.services = Services(
                store=store,
                documents=DocumentService(self.settings, store, pipeline),
                chat=ChatService(agent, CitationVerifier(), self.error_classifier),
            )
            try:
                yield
            finally:
                self.services = None

    def _create_missing_models(self, api_key: SecretStr) -> None:
        if self._embeddings is None:
            from langchain_google_genai import GoogleGenerativeAIEmbeddings

            self._embeddings = GoogleGenerativeAIEmbeddings(model=self.settings.embedding_model, api_key=api_key)
        if self._chat_model is None:
            from langchain_google_genai import ChatGoogleGenerativeAI

            self._chat_model = ChatGoogleGenerativeAI(model=self.settings.chat_model, api_key=api_key)
