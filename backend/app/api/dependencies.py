from typing import Annotated

from fastapi import Depends, HTTPException, Request

from app.core.config import Settings
from app.rag.agent import Agent
from app.rag.vectorstore import DocumentStore

NOT_CONFIGURED_DETAIL = "Не задан GOOGLE_API_KEY"


def require_configured(request: Request) -> None:
    if not getattr(request.app.state, "configured", False):
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED_DETAIL)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_store(request: Request) -> DocumentStore:
    return request.app.state.store


def get_agent(request: Request) -> Agent:
    return request.app.state.agent


SettingsDep = Annotated[Settings, Depends(get_settings)]
StoreDep = Annotated[DocumentStore, Depends(get_store)]
AgentDep = Annotated[Agent, Depends(get_agent)]
