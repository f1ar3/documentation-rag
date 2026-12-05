from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.core.container import AppContainer, Services
from app.services.chat import ChatService
from app.services.documents import DocumentService

NOT_CONFIGURED_DETAIL = "Не задан GOOGLE_API_KEY"


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def require_configured(container: Annotated[AppContainer, Depends(get_container)]) -> None:
    if not container.configured:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED_DETAIL)


def get_services(container: Annotated[AppContainer, Depends(get_container)]) -> Services:
    if container.services is None:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED_DETAIL)
    return container.services


def get_document_service(services: Annotated[Services, Depends(get_services)]) -> DocumentService:
    return services.documents


def get_chat_service(services: Annotated[Services, Depends(get_services)]) -> ChatService:
    return services.chat


DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]
ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]
