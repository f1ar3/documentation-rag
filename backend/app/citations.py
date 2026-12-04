from __future__ import annotations

import re
from typing import TypedDict

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

SEARCH_TOOL_NAME = "search_documents"


class Source(TypedDict):
    source: str
    page: int | None
    section: str | None


def format_label(src: Source) -> str:
    if src["page"] is not None:
        return f"[{src['source']}, стр. {src['page']}]"
    if src["section"]:
        return f'[{src["source"]}, раздел "{src["section"]}"]'
    return f"[{src['source']}]"


# Имя: любые символы, кроме скобок, кавычек и переводов строки, с поддерживаемым расширением в конце.
CITATION_RE = re.compile(
    r"\[\s*(?P<name>[^\[\]\"\n]+?\.(?:pdf|docx|md|txt))"
    r"(?:\s*,\s*стр\.\s?(?P<page>\d+)|\s*,\s*раздел\s+\"(?P<section>[^\"\[\]\n]+)\")?"
    r"\s*\]",
    re.IGNORECASE,
)


def parse_citation(match: re.Match[str]) -> Source:
    page = match.group("page")
    return {
        "source": match.group("name").strip(),
        "page": int(page) if page is not None else None,
        "section": match.group("section"),
    }


def extract_sources(answer: str, found: list[Source]) -> list[Source]:
    """Метки из ответа, которые действительно вернул поиск, без повторов, в порядке упоминания."""
    result: list[Source] = []
    for match in CITATION_RE.finditer(answer):
        src = parse_citation(match)
        if src in found and src not in result:
            result.append(src)
    return result


def found_sources_for_turn(messages: list[BaseMessage]) -> list[Source]:
    """Все источники из search_documents после предыдущего законченного ответа.

    Учитываются и поиски оборвавшегося хода: на повторный вопрос модель может ответить по ним.
    """
    start = 0
    for i, msg in enumerate(messages[:-1]):
        if isinstance(msg, AIMessage) and not msg.tool_calls:
            start = i + 1
    result: list[Source] = []
    for msg in messages[start:]:
        if isinstance(msg, ToolMessage) and msg.name == SEARCH_TOOL_NAME:
            for src in msg.artifact or []:
                if src not in result:
                    result.append(src)
    return result
