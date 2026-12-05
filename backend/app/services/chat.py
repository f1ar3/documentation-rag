from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any, cast

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.runnables import RunnableConfig

from app.core.errors import classify_llm_error
from app.rag.agent import Agent
from app.rag.citations import Source, extract_sources, found_sources_for_turn

logger = logging.getLogger(__name__)

MODEL_NODE = "model"
TOOLS_NODE = "tools"
INTERRUPTED_TOOL_RESULT = "Поиск прерван из-за ошибки."


def _config(thread_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": thread_id}}


def _is_final_answer(msg: BaseMessage) -> bool:
    return isinstance(msg, AIMessage) and not msg.tool_calls


def _answer_sources(messages: list[BaseMessage], index: int) -> list[Source]:
    """Источники ответа с индексом `index`: метки из ответа, которые вернул поиск того же хода."""
    return extract_sources(messages[index].text, found_sources_for_turn(messages[: index + 1]))


async def _state_messages(agent: Agent, thread_id: str) -> list[BaseMessage]:
    state = await agent.aget_state(_config(thread_id))
    return list((state.values or {}).get("messages", []))


def _dangling_tool_calls(messages: list[BaseMessage]) -> list[ToolCall]:
    """Вызовы инструментов последнего AIMessage, на которые нет ToolMessage."""
    for i in range(len(messages) - 1, -1, -1):
        msg = messages[i]
        if isinstance(msg, AIMessage):
            answered = {m.tool_call_id for m in messages[i + 1 :] if isinstance(m, ToolMessage)}
            return [tc for tc in msg.tool_calls if tc["id"] not in answered]
        if isinstance(msg, HumanMessage):
            return []
    return []


async def _repair_thread(agent: Agent, thread_id: str) -> None:
    """Дописывает результаты к вызовам инструментов, оставшимся без ответа после сбоя или отмены.

    Gemini отклоняет историю, где на каждый tool_call нет своего ToolMessage.
    Запись идёт от имени узла "tools", как обычные результаты инструментов.
    """
    config = _config(thread_id)
    dangling = _dangling_tool_calls(await _state_messages(agent, thread_id))
    if not dangling:
        return
    results = [
        ToolMessage(content=INTERRUPTED_TOOL_RESULT, tool_call_id=tc["id"], name=tc["name"]) for tc in dangling
    ]
    await agent.aupdate_state(config, {"messages": results}, as_node=TOOLS_NODE)


async def _safe_repair(agent: Agent, thread_id: str) -> None:
    """_repair_thread без исключений: неудачная починка только пишется в лог."""
    try:
        await _repair_thread(agent, thread_id)
    except Exception:
        logger.exception("Не удалось восстановить историю чата %s", thread_id)


async def stream_answer(agent: Agent, thread_id: str, message: str) -> AsyncIterator[dict]:
    """События: token* -> sources -> done, при ошибке token* -> error -> done."""
    config = _config(thread_id)
    # Прошлый запуск мог прерваться посреди вызова инструмента (кнопка "Стоп" или смена чата).
    await _safe_repair(agent, thread_id)
    try:
        async for item in agent.astream(
            {"messages": [{"role": "user", "content": message}]}, config, stream_mode="messages"
        ):
            chunk, metadata = cast("tuple[BaseMessage, dict[str, Any]]", item)
            if not isinstance(chunk, AIMessageChunk) or metadata.get("langgraph_node") != MODEL_NODE:
                continue
            text = chunk.text
            if text:
                yield {"event": "token", "data": {"text": text}}

        messages = await _state_messages(agent, thread_id)
        answer = ""
        sources: list[Source] = []
        if messages and _is_final_answer(messages[-1]):
            answer = messages[-1].text
            sources = _answer_sources(messages, len(messages) - 1)
        yield {"event": "sources", "data": {"answer": answer, "sources": sources}}
    except asyncio.CancelledError:
        # Клиент отключился, sse-starlette отменил генератор. Чиним историю под shield,
        # чтобы отмена не прервала починку, и пробрасываем отмену дальше.
        try:
            await asyncio.shield(_safe_repair(agent, thread_id))
        except asyncio.CancelledError:
            pass  # повторная отмена: починка под shield всё равно завершится
        raise
    except Exception as exc:
        logger.warning("Ошибка при генерации ответа в чате %s", thread_id, exc_info=True)
        await _safe_repair(agent, thread_id)
        yield {"event": "error", "data": {"message": classify_llm_error(exc)[1]}}
    yield {"event": "done", "data": {}}


async def get_history(agent: Agent, thread_id: str) -> list[dict]:
    """Вопросы пользователя и финальные ответы, без вызовов инструментов и их результатов."""
    messages = await _state_messages(agent, thread_id)
    history: list[dict] = []
    for i, msg in enumerate(messages):
        if isinstance(msg, HumanMessage):
            history.append({"role": "user", "content": msg.text, "sources": []})
        elif _is_final_answer(msg) and msg.text:
            history.append({"role": "assistant", "content": msg.text, "sources": _answer_sources(messages, i)})
    return history
