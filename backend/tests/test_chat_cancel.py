import asyncio

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.core.errors import LlmErrorClassifier
from app.rag.agent import RagAgent
from app.rag.citations import CitationVerifier
from app.services.chat import INTERRUPTED_TOOL_RESULT, ChatEvent, ChatService
from tests.fakes import ScriptedChatModel

THREAD_ID = "t1"


def dangling_call_ids(messages) -> list[str]:
    call_ids: list[str] = []
    for index, message in enumerate(messages):
        if isinstance(message, AIMessage) and message.tool_calls:
            answered = {later.tool_call_id for later in messages[index + 1 :] if isinstance(later, ToolMessage)}
            call_ids += [tool_call["id"] for tool_call in message.tool_calls if tool_call["id"] not in answered]
    return call_ids


def make_chat_service(model) -> tuple[ChatService, asyncio.Event]:
    search_started = asyncio.Event()
    never_set = asyncio.Event()

    @tool("search_documents", description="Поиск.")
    async def search_documents(query: str) -> str:
        search_started.set()
        await never_set.wait()
        return "unreachable"

    graph = create_agent(model, tools=[search_documents], checkpointer=InMemorySaver())
    service = ChatService(RagAgent(graph), CitationVerifier(), LlmErrorClassifier())
    return service, search_started


async def consume(service: ChatService, question: str) -> list[ChatEvent]:
    return [event async for event in service.stream_answer(THREAD_ID, question)]


def search_call() -> AIMessage:
    return AIMessage("", tool_calls=[{"id": "c1", "name": "search_documents", "args": {"query": "отпуск"}}])


async def test_cancel_during_tool_call_keeps_thread_usable():
    model = ScriptedChatModel(responses=[search_call(), AIMessage("Привет!")])
    service, search_started = make_chat_service(model)

    task = asyncio.create_task(consume(service, "Сколько дней отпуска?"))
    await asyncio.wait_for(search_started.wait(), timeout=5)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    else:
        raise AssertionError("the stream must propagate cancellation")

    assert dangling_call_ids(await service.agent.messages(THREAD_ID)) == []

    events = await consume(service, "Привет")
    assert [event.name for event in events][-2:] == ["sources", "done"]
    assert "".join(event.data["text"] for event in events if event.name == "token") == "Привет!"

    next_input = model.calls[-1]
    assert isinstance(next_input[-1], HumanMessage) and next_input[-1].content == "Привет"
    assert dangling_call_ids(next_input) == []
    assert any(
        isinstance(message, ToolMessage) and message.content == INTERRUPTED_TOOL_RESULT for message in next_input
    )


async def test_dangling_call_from_older_turn_is_repaired_before_next_run():
    model = ScriptedChatModel(responses=[AIMessage("Привет!")])
    service, _ = make_chat_service(model)
    config = {"configurable": {"thread_id": THREAD_ID}}
    messages = [HumanMessage("Сколько дней отпуска?"), search_call()]
    await service.agent.graph.aupdate_state(config, {"messages": messages}, as_node="model")
    assert dangling_call_ids(await service.agent.messages(THREAD_ID)) == ["c1"]

    events = await consume(service, "Привет")
    assert events[-1] == ChatEvent.done()
    assert dangling_call_ids(model.calls[-1]) == []


async def test_repair_failure_at_start_does_not_break_turn(caplog, monkeypatch):
    model = ScriptedChatModel(responses=[AIMessage("Привет!")])
    service, _ = make_chat_service(model)

    original_get_state = service.agent.graph.aget_state
    call_count = {"value": 0}

    async def flaky_get_state(*args, **kwargs):
        call_count["value"] += 1
        if call_count["value"] == 1:
            raise RuntimeError("sqlite is down")
        return await original_get_state(*args, **kwargs)

    monkeypatch.setattr(service.agent.graph, "aget_state", flaky_get_state)
    events = await consume(service, "Привет")
    assert [event.name for event in events][-2:] == ["sources", "done"]
    assert any("Не удалось восстановить историю чата" in record.getMessage() for record in caplog.records)


def test_chat_event_serializes_cyrillic_without_escaping():
    assert ChatEvent.token("Отпуск").to_sse() == {"event": "token", "data": '{"text": "Отпуск"}'}
    assert ChatEvent.done().to_sse() == {"event": "done", "data": "{}"}
