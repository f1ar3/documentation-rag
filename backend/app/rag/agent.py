from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, BaseMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from app.rag.citations import SEARCH_TOOL_NAME, CitationFormat, Source
from app.rag.vectorstore import DocumentStore

NO_ANSWER = "В загруженных документах нет ответа на этот вопрос"
EMPTY_STORE = "База документов пуста. Загрузите регламенты (PDF, DOCX, MD, TXT)."
NOTHING_FOUND = "Ничего не найдено."
NO_DOCUMENTS = "Документы не загружены."
FRAGMENT_SEPARATOR = "\n\n---\n\n"
LIST_TOOL_NAME = "list_documents"

SYSTEM_PROMPT = f"""Ты - ассистент по внутренним регламентам компании. Ты отвечаешь сотрудникам на вопросы по загруженным документам.

Правила:
1. Для любого вопроса по содержанию регламентов сначала вызови инструмент {SEARCH_TOOL_NAME}, в том числе для уточняющих вопросов, даже если ответ уже был в предыдущих сообщениях диалога: метки засчитываются только из поиска по текущему вопросу. Если найденного недостаточно, вызови его ещё раз с другой формулировкой запроса (синонимы, более общий или более узкий запрос).
2. Отвечай только на основе найденных фрагментов. Ничего не придумывай и не используй знания со стороны.
3. После каждого утверждения ставь метку источника. Метку копируй дословно из заголовка фрагмента, на котором основано утверждение, например [otpuska.pdf, стр. 3], [komandirovki.docx, раздел "3. Суточные"] или [faq.txt]. Не меняй и не сокращай метки, не придумывай новые. Каждую метку пиши в своих квадратных скобках, никогда не объединяй несколько страниц или файлов в одной метке: правильно [a.pdf, стр. 2] [a.pdf, стр. 3], неправильно [a.pdf, стр. 2, 3].
4. Если в найденных фрагментах нет ответа, ответь ровно: "{NO_ANSWER}" и не ставь никаких меток.
5. На приветствия, благодарности и вопросы о самом диалоге (например, что спрашивали раньше) отвечай без поиска и без меток.
6. Если спрашивают, какие документы загружены, вызови инструмент {LIST_TOOL_NAME}.

Отвечай на русском языке, кратко и по делу. Не используй длинные и средние тире, вместо них пиши дефис "-"."""

SEARCH_TOOL_DESCRIPTION = (
    "Ищет фрагменты внутренних регламентов, относящиеся к запросу. Каждый фрагмент начинается с метки источника."
)
LIST_TOOL_DESCRIPTION = "Возвращает список загруженных документов с количеством фрагментов."


class DocumentSearchTools:
    def __init__(self, store: DocumentStore, search_limit: int):
        self._store = store
        self._search_limit = search_limit

    def search(self, query: str) -> tuple[str, list[Source]]:
        hits = self._store.search(query, self._search_limit)
        if not hits:
            return (NOTHING_FOUND if self._store.list_documents() else EMPTY_STORE), []
        sources: list[Source] = []
        fragments: list[str] = []
        for hit in hits:
            source = hit.to_source()
            fragments.append(f"{CitationFormat.format(source)}\n{hit.text}")
            if source not in sources:
                sources.append(source)
        return FRAGMENT_SEPARATOR.join(fragments), sources

    def list_documents(self) -> str:
        documents = self._store.list_documents()
        if not documents:
            return NO_DOCUMENTS
        return "\n".join(f"- {document.name} ({document.chunks} фрагм.)" for document in documents)

    def as_tools(self) -> list[BaseTool]:
        return [
            StructuredTool.from_function(
                func=self.search,
                name=SEARCH_TOOL_NAME,
                description=SEARCH_TOOL_DESCRIPTION,
                response_format="content_and_artifact",
            ),
            StructuredTool.from_function(
                func=self.list_documents,
                name=LIST_TOOL_NAME,
                description=LIST_TOOL_DESCRIPTION,
            ),
        ]


class RagAgent:
    MODEL_NODE = "model"
    TOOLS_NODE = "tools"

    def __init__(self, graph: CompiledStateGraph):
        self.graph = graph

    @classmethod
    def create(
        cls, model: BaseChatModel, tools: DocumentSearchTools, checkpointer: BaseCheckpointSaver
    ) -> RagAgent:
        graph = create_agent(model, tools=tools.as_tools(), system_prompt=SYSTEM_PROMPT, checkpointer=checkpointer)
        return cls(graph)

    async def stream_tokens(self, thread_id: str, question: str) -> AsyncIterator[str]:
        stream = self.graph.astream(
            {"messages": [{"role": "user", "content": question}]},
            self._config(thread_id),
            stream_mode="messages",
        )
        async for item in stream:
            chunk, metadata = cast("tuple[BaseMessage, dict[str, Any]]", item)
            if not isinstance(chunk, AIMessageChunk) or metadata.get("langgraph_node") != self.MODEL_NODE:
                continue
            if chunk.text:
                yield chunk.text

    async def messages(self, thread_id: str) -> list[BaseMessage]:
        state = await self.graph.aget_state(self._config(thread_id))
        return list((state.values or {}).get("messages", []))

    async def append_tool_results(self, thread_id: str, results: list[ToolMessage]) -> None:
        await self.graph.aupdate_state(self._config(thread_id), {"messages": results}, as_node=self.TOOLS_NODE)

    @staticmethod
    def _config(thread_id: str) -> RunnableConfig:
        return {"configurable": {"thread_id": thread_id}}
