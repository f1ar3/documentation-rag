from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import SecretStr

from app.api import chat, documents
from app.api.dependencies import require_configured
from app.core.config import Settings
from app.core.errors import classify_llm_error
from app.rag.agent import build_agent
from app.rag.vectorstore import DocumentStore
from app.services.documents import (
    DocumentError,
    DocumentNotFoundError,
    DocumentTooLargeError,
    IndexingError,
    UnreadableDocumentError,
)

_DOCUMENT_ERROR_STATUS: dict[type[Exception], int] = {
    DocumentNotFoundError: 404,
    DocumentTooLargeError: 413,
    UnreadableDocumentError: 422,
}

health_router = APIRouter()


@health_router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _document_error_response(_request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, IndexingError):
        status, detail = classify_llm_error(exc.__cause__ or exc)
        return JSONResponse({"detail": detail}, status_code=status)
    return JSONResponse({"detail": str(exc)}, status_code=_DOCUMENT_ERROR_STATUS.get(type(exc), 400))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    app.state.store = None
    app.state.agent = None
    if not app.state.configured:
        yield
        return
    store = DocumentStore(
        settings.chroma_dir,
        app.state.embeddings,
        candidates=settings.retrieval_candidates,
        bm25_weight=settings.bm25_weight,
    )
    async with AsyncSqliteSaver.from_conn_string(str(settings.checkpoints_path)) as checkpointer:
        app.state.store = store
        app.state.agent = build_agent(app.state.chat_model, store, settings.search_k, checkpointer)
        yield


def create_app(
    settings: Settings | None = None,
    *,
    embeddings: Embeddings | None = None,
    chat_model: BaseChatModel | None = None,
) -> FastAPI:
    settings = settings or Settings()
    for directory in (settings.data_dir, settings.uploads_dir, settings.chroma_dir):
        directory.mkdir(parents=True, exist_ok=True)

    if settings.google_api_key:
        api_key = SecretStr(settings.google_api_key)
        if embeddings is None:
            from langchain_google_genai import GoogleGenerativeAIEmbeddings

            embeddings = GoogleGenerativeAIEmbeddings(
                model=settings.embedding_model,
                api_key=api_key,
            )
        if chat_model is None:
            from langchain_google_genai import ChatGoogleGenerativeAI

            chat_model = ChatGoogleGenerativeAI(
                model=settings.chat_model,
                api_key=api_key,
            )

    app = FastAPI(title="Documentation RAG", lifespan=lifespan)
    app.state.settings = settings
    app.state.embeddings = embeddings
    app.state.chat_model = chat_model
    app.state.configured = embeddings is not None and chat_model is not None
    app.add_exception_handler(DocumentError, _document_error_response)

    app.include_router(health_router)
    api = APIRouter(prefix="/api", dependencies=[Depends(require_configured)])
    api.include_router(documents.router)
    api.include_router(chat.router)
    app.include_router(api)
    return app
