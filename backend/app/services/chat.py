from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolCall, ToolMessage

from app.core.errors import LlmErrorClassifier
from app.rag.agent import RagAgent
from app.rag.citations import CitationVerifier, Source

logger = logging.getLogger(__name__)

INTERRUPTED_TOOL_RESULT = "Поиск прерван из-за ошибки."


@dataclass(frozen=True)
class ChatEvent:
    name: str
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def token(cls, text: str) -> ChatEvent:
        return cls("token", {"text": text})

    @classmethod
    def sources(cls, answer: str, sources: list[Source]) -> ChatEvent:
        return cls("sources", {"answer": answer, "sources": sources})

    @classmethod
    def error(cls, message: str) -> ChatEvent:
        return cls("error", {"message": message})

    @classmethod
    def done(cls) -> ChatEvent:
        return cls("done")

    def to_sse(self) -> dict[str, str]:
        return {"event": self.name, "data": json.dumps(self.data, ensure_ascii=False)}


@dataclass(frozen=True)
class HistoryMessage:
    role: str
    content: str
    sources: list[Source]


class ChatService:
    def __init__(self, agent: RagAgent, verifier: CitationVerifier, error_classifier: LlmErrorClassifier):
        self.agent = agent
        self._verifier = verifier
        self._error_classifier = error_classifier

    async def stream_answer(self, thread_id: str, question: str) -> AsyncIterator[ChatEvent]:
        await self._safe_repair(thread_id)
        try:
            async for token in self.agent.stream_tokens(thread_id, question):
                yield ChatEvent.token(token)
            yield await self._final_answer(thread_id)
        except asyncio.CancelledError:
            try:
                await asyncio.shield(self._safe_repair(thread_id))
            except asyncio.CancelledError:
                pass
            raise
        except Exception as error:
            logger.warning("Ошибка при генерации ответа в чате %s", thread_id, exc_info=True)
            await self._safe_repair(thread_id)
            yield ChatEvent.error(self._error_classifier.classify(error).message)
        yield ChatEvent.done()

    async def history(self, thread_id: str) -> list[HistoryMessage]:
        messages = await self.agent.messages(thread_id)
        history: list[HistoryMessage] = []
        for index, message in enumerate(messages):
            if isinstance(message, HumanMessage):
                history.append(HistoryMessage("user", message.text, []))
            elif self._is_final_answer(message) and message.text:
                sources = self._verifier.answer_sources(messages, index)
                history.append(HistoryMessage("assistant", message.text, sources))
        return history

    async def _final_answer(self, thread_id: str) -> ChatEvent:
        messages = await self.agent.messages(thread_id)
        if not messages or not self._is_final_answer(messages[-1]):
            return ChatEvent.sources("", [])
        last_index = len(messages) - 1
        return ChatEvent.sources(messages[-1].text, self._verifier.answer_sources(messages, last_index))

    async def _safe_repair(self, thread_id: str) -> None:
        try:
            await self._repair_thread(thread_id)
        except Exception:
            logger.exception("Не удалось восстановить историю чата %s", thread_id)

    async def _repair_thread(self, thread_id: str) -> None:
        dangling = self._dangling_tool_calls(await self.agent.messages(thread_id))
        if not dangling:
            return
        results = [
            ToolMessage(content=INTERRUPTED_TOOL_RESULT, tool_call_id=tool_call["id"], name=tool_call["name"])
            for tool_call in dangling
        ]
        await self.agent.append_tool_results(thread_id, results)

    @staticmethod
    def _dangling_tool_calls(messages: list[BaseMessage]) -> list[ToolCall]:
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if isinstance(message, AIMessage):
                answered = {
                    later.tool_call_id for later in messages[index + 1 :] if isinstance(later, ToolMessage)
                }
                return [tool_call for tool_call in message.tool_calls if tool_call["id"] not in answered]
            if isinstance(message, HumanMessage):
                return []
        return []

    @staticmethod
    def _is_final_answer(message: BaseMessage) -> bool:
        return isinstance(message, AIMessage) and not message.tool_calls
