import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.rag.agent import SYSTEM_PROMPT, DocumentSearchTools, RagAgent
from app.rag.vectorstore import DocumentStore
from tests.fakes import RaiseAfter, ScriptedChatModel


@pytest.fixture
def store(tmp_path) -> DocumentStore:
    return DocumentStore(tmp_path / "chroma", DeterministicFakeEmbedding(size=64))


def chunk(text: str, source: str, page: int | None = None, section: str | None = None, index: int = 0) -> Document:
    return Document(
        page_content=text, metadata={"source": source, "page": page, "section": section, "chunk_index": index}
    )


def tools_by_name(store: DocumentStore, search_limit: int = 5):
    return {tool.name: tool for tool in DocumentSearchTools(store, search_limit).as_tools()}


def call(tool, args: dict) -> ToolMessage:
    return tool.invoke({"type": "tool_call", "id": "call-1", "name": tool.name, "args": args})


def create_agent(model: ScriptedChatModel, store: DocumentStore) -> RagAgent:
    return RagAgent.create(model, DocumentSearchTools(store, 5), InMemorySaver())


def thread_config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def test_search_tool_format_and_artifact(store):
    store.add("a.pdf", [chunk("Ежегодный отпуск 28 календарных дней.", "a.pdf", page=2)])
    message = call(tools_by_name(store)["search_documents"], {"query": "отпуск"})
    assert isinstance(message, ToolMessage)
    assert message.content.startswith("[a.pdf, стр. 2]\nЕжегодный отпуск")
    assert message.artifact == [{"source": "a.pdf", "page": 2, "section": None}]

    store.add("b.md", [chunk("Ноутбук выдаёт ИТ-отдел.", "b.md", section="Оборудование")])
    message = call(tools_by_name(store)["search_documents"], {"query": "ноутбук"})
    assert '[b.md, раздел "Оборудование"]\nНоутбук' in message.content
    assert "\n\n---\n\n" in message.content
    assert {"source": "b.md", "page": None, "section": "Оборудование"} in message.artifact
    assert len(message.artifact) == 2


def test_search_tool_respects_limit(store):
    store.add("c.txt", [chunk(f"фрагмент {index}", "c.txt", index=index) for index in range(4)])
    message = call(tools_by_name(store, search_limit=2)["search_documents"], {"query": "фрагмент"})
    assert message.content.count("[c.txt]") == 2


def test_search_tool_empty_store(store):
    message = call(tools_by_name(store)["search_documents"], {"query": "отпуск"})
    assert message.content == "База документов пуста. Загрузите регламенты (PDF, DOCX, MD, TXT)."
    assert message.artifact == []


def test_tools_have_descriptions_for_the_model(store):
    tools = tools_by_name(store)
    assert "метки источника" in tools["search_documents"].description
    assert "список загруженных документов" in tools["list_documents"].description
    assert list(tools["search_documents"].args) == ["query"]
    assert tools["list_documents"].args == {}


def test_list_documents_tool(store):
    tool = tools_by_name(store)["list_documents"]
    assert call(tool, {}).content == "Документы не загружены."
    store.add("a.pdf", [chunk("x", "a.pdf", page=1, index=0), chunk("y", "a.pdf", page=1, index=1)])
    store.add("b.md", [chunk("z", "b.md")])
    assert call(tool, {}).content == "- a.pdf (2 фрагм.)\n- b.md (1 фрагм.)"


def test_system_prompt_requirements():
    assert "search_documents" in SYSTEM_PROMPT
    assert "list_documents" in SYSTEM_PROMPT
    assert "В загруженных документах нет ответа на этот вопрос" in SYSTEM_PROMPT
    assert "—" not in SYSTEM_PROMPT and "–" not in SYSTEM_PROMPT


async def test_agent_calls_search_then_answers(store):
    store.add("a.pdf", [chunk("Ежегодный отпуск 28 календарных дней.", "a.pdf", page=2)])
    model = ScriptedChatModel(
        responses=[
            AIMessage("", tool_calls=[{"name": "search_documents", "args": {"query": "отпуск"}, "id": "c1"}]),
            AIMessage("28 дней [a.pdf, стр. 2]"),
        ]
    )
    agent = create_agent(model, store)
    state = await agent.graph.ainvoke({"messages": [HumanMessage("Сколько дней отпуска?")]}, thread_config("t1"))
    tool_messages = [message for message in state["messages"] if isinstance(message, ToolMessage)]
    assert [message.name for message in tool_messages] == ["search_documents"]
    assert tool_messages[0].artifact == [{"source": "a.pdf", "page": 2, "section": None}]
    last_message = state["messages"][-1]
    assert isinstance(last_message, AIMessage)
    assert last_message.content == "28 дней [a.pdf, стр. 2]"


async def test_agent_streams_only_model_tokens(store):
    store.add("a.pdf", [chunk("Ежегодный отпуск 28 календарных дней.", "a.pdf", page=2)])
    model = ScriptedChatModel(
        responses=[
            AIMessage("", tool_calls=[{"name": "search_documents", "args": {"query": "отпуск"}, "id": "c1"}]),
            AIMessage("28 дней [a.pdf, стр. 2]"),
        ]
    )
    agent = create_agent(model, store)
    tokens = [token async for token in agent.stream_tokens("t1", "Сколько дней отпуска?")]
    assert "".join(tokens) == "28 дней [a.pdf, стр. 2]"
    messages = await agent.messages("t1")
    assert [type(message).__name__ for message in messages] == ["HumanMessage", "AIMessage", "ToolMessage", "AIMessage"]


async def test_memory_by_thread(store):
    model = ScriptedChatModel(
        responses=[AIMessage("Привет!"), AIMessage("Вы спросили про привет."), AIMessage("Здравствуйте!")]
    )
    agent = create_agent(model, store)

    def human_texts(messages):
        return [message.content for message in messages if isinstance(message, HumanMessage)]

    await agent.graph.ainvoke({"messages": [HumanMessage("Привет")]}, thread_config("t1"))
    await agent.graph.ainvoke({"messages": [HumanMessage("Что я спросил?")]}, thread_config("t1"))
    assert human_texts(model.calls[-1]) == ["Привет", "Что я спросил?"]

    await agent.graph.ainvoke({"messages": [HumanMessage("Новый диалог")]}, thread_config("t2"))
    assert human_texts(model.calls[-1]) == ["Новый диалог"]


async def test_scripted_streams_text_in_several_chunks():
    model = ScriptedChatModel(responses=[AIMessage("Ежегодный отпуск 28 дней")])
    chunks = [stream_chunk async for stream_chunk in model.astream("вопрос")]
    assert len(chunks) >= 2
    assert "".join(stream_chunk.content for stream_chunk in chunks) == "Ежегодный отпуск 28 дней"


def test_scripted_sync_stream_and_invoke():
    model = ScriptedChatModel(responses=[AIMessage("раз два три"), AIMessage("ответ")])
    chunks = list(model.stream("вопрос"))
    assert len(chunks) >= 2
    assert "".join(stream_chunk.content for stream_chunk in chunks) == "раз два три"
    assert model.invoke("ещё").content == "ответ"
    assert len(model.calls) == 2


async def test_scripted_tool_calls_survive_streaming():
    tool_call = {"name": "search_documents", "args": {"query": "отпуск"}, "id": "c1"}
    model = ScriptedChatModel(responses=[AIMessage("Ищу", tool_calls=[tool_call])])
    aggregated = None
    async for stream_chunk in model.astream("вопрос"):
        assert isinstance(stream_chunk, AIMessageChunk)
        aggregated = stream_chunk if aggregated is None else aggregated + stream_chunk
    assert aggregated.content == "Ищу"
    calls = [(call["name"], call["args"], call["id"]) for call in aggregated.tool_calls]
    assert calls == [("search_documents", {"query": "отпуск"}, "c1")]


async def test_scripted_ainvoke_keeps_tool_calls():
    tool_call = {"name": "list_documents", "args": {}, "id": "c9"}
    model = ScriptedChatModel(responses=[AIMessage("", tool_calls=[tool_call])])
    message = await model.ainvoke("вопрос")
    assert [(call["name"], call["args"], call["id"]) for call in message.tool_calls] == [("list_documents", {}, "c9")]


async def test_scripted_raise_after_yields_text_then_raises():
    model = ScriptedChatModel(responses=[RaiseAfter("Начало ответа", RuntimeError("429 лимит"))])
    received = []
    with pytest.raises(RuntimeError, match="429 лимит"):
        async for stream_chunk in model.astream("вопрос"):
            received.append(stream_chunk.content)
    assert "".join(received) == "Начало ответа"


def test_scripted_runs_out_of_responses():
    model = ScriptedChatModel(responses=[AIMessage("один")])
    model.invoke("a")
    with pytest.raises(RuntimeError, match="ran out of responses"):
        model.invoke("b")


def test_scripted_bind_tools_returns_self():
    model = ScriptedChatModel(responses=[])
    assert model.bind_tools([]) is model


def test_system_prompt_requires_separate_brackets():
    assert "[a.pdf, стр. 2] [a.pdf, стр. 3]" in SYSTEM_PROMPT


def test_system_prompt_requires_search_for_follow_ups_and_no_dashes_in_answers():
    assert "в том числе для уточняющих вопросов" in SYSTEM_PROMPT
    assert "Не используй длинные и средние тире" in SYSTEM_PROMPT
