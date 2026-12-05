from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter
from fastapi import Path as PathParam
from pydantic import BaseModel, Field, field_validator
from sse_starlette import EventSourceResponse

from app.api.dependencies import ChatServiceDep
from app.services.chat import ChatService

router = APIRouter(prefix="/chat")


class ChatRequest(BaseModel):
    thread_id: str = Field(min_length=1, max_length=100)
    message: str = Field(min_length=1, max_length=4000)

    @field_validator("message")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Сообщение не может состоять только из пробелов")
        return value


async def _sse_events(chat_service: ChatService, thread_id: str, question: str) -> AsyncIterator[dict[str, str]]:
    async for event in chat_service.stream_answer(thread_id, question):
        yield event.to_sse()


@router.post("")
async def chat(chat_service: ChatServiceDep, body: ChatRequest) -> EventSourceResponse:
    return EventSourceResponse(_sse_events(chat_service, body.thread_id, body.message))


@router.get("/{thread_id}/history")
async def chat_history(
    chat_service: ChatServiceDep, thread_id: Annotated[str, PathParam(min_length=1, max_length=100)]
) -> dict[str, list[dict]]:
    return {"messages": [asdict(message) for message in await chat_service.history(thread_id)]}
