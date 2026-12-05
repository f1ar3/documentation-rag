from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from app.api import chat, documents
from app.api.dependencies import require_configured
from app.core.config import Settings
from app.core.container import AppContainer
from app.core.errors import LlmErrorClassifier
from app.services.documents import (
    DocumentError,
    DocumentNotFoundError,
    DocumentTooLargeError,
    IndexingError,
    UnreadableDocumentError,
)

health_router = APIRouter()


@health_router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


class DocumentErrorHandler:
    _STATUS_CODES: dict[type[Exception], int] = {
        DocumentNotFoundError: 404,
        DocumentTooLargeError: 413,
        UnreadableDocumentError: 422,
    }
    _DEFAULT_STATUS_CODE = 400

    def __init__(self, error_classifier: LlmErrorClassifier):
        self._error_classifier = error_classifier

    def __call__(self, _request: Request, error: Exception) -> JSONResponse:
        if isinstance(error, IndexingError):
            classified = self._error_classifier.classify(error.__cause__ or error)
            return JSONResponse({"detail": classified.message}, status_code=classified.status_code)
        status_code = self._STATUS_CODES.get(type(error), self._DEFAULT_STATUS_CODE)
        return JSONResponse({"detail": str(error)}, status_code=status_code)


def create_app(
    settings: Settings | None = None,
    *,
    embeddings: Embeddings | None = None,
    chat_model: BaseChatModel | None = None,
) -> FastAPI:
    container = AppContainer(settings or Settings(), embeddings=embeddings, chat_model=chat_model)
    container.prepare_directories()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with container.running():
            yield

    app = FastAPI(title="Documentation RAG", lifespan=lifespan)
    app.state.container = container
    app.add_exception_handler(DocumentError, DocumentErrorHandler(container.error_classifier))

    app.include_router(health_router)
    api_router = APIRouter(prefix="/api", dependencies=[Depends(require_configured)])
    api_router.include_router(documents.router)
    api_router.include_router(chat.router)
    app.include_router(api_router)
    return app
