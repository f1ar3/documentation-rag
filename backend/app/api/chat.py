import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter
from fastapi import Path as PathParam
from pydantic import BaseModel, Field, field_validator
from sse_starlette import EventSourceResponse

from app.api.dependencies import AgentDep
from app.rag.agent import Agent
from app.services.chat import get_history, stream_answer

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


async def _sse_events(agent: Agent, thread_id: str, message: str) -> AsyncIterator[dict[str, str]]:
    async for event in stream_answer(agent, thread_id, message):
        yield {"event": event["event"], "data": json.dumps(event["data"], ensure_ascii=False)}


@router.post("")
async def chat(agent: AgentDep, body: ChatRequest) -> EventSourceResponse:
    return EventSourceResponse(_sse_events(agent, body.thread_id, body.message))


@router.get("/{thread_id}/history")
async def chat_history(
    agent: AgentDep, thread_id: Annotated[str, PathParam(min_length=1, max_length=100)]
) -> dict[str, list[dict]]:
    return {"messages": await get_history(agent, thread_id)}
