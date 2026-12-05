from __future__ import annotations

import re
from typing import TypedDict

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

SEARCH_TOOL_NAME = "search_documents"


class Source(TypedDict):
    source: str
    page: int | None
    section: str | None


class CitationFormat:
    PATTERN = re.compile(
        r"\[\s*(?P<name>[^\[\]\"\n]+?\.(?:pdf|docx|md|txt))"
        r"(?:\s*,\s*стр\.\s?(?P<page>\d+)|\s*,\s*раздел\s+\"(?P<section>[^\"\[\]\n]+)\")?"
        r"\s*\]",
        re.IGNORECASE,
    )

    @staticmethod
    def format(source: Source) -> str:
        if source["page"] is not None:
            return f"[{source['source']}, стр. {source['page']}]"
        if source["section"]:
            return f'[{source["source"]}, раздел "{source["section"]}"]'
        return f"[{source['source']}]"

    @classmethod
    def parse_all(cls, text: str) -> list[Source]:
        return [cls._parse(match) for match in cls.PATTERN.finditer(text)]

    @staticmethod
    def _parse(match: re.Match[str]) -> Source:
        page = match.group("page")
        return {
            "source": match.group("name").strip(),
            "page": int(page) if page is not None else None,
            "section": match.group("section"),
        }


class CitationVerifier:
    def __init__(self, search_tool_name: str = SEARCH_TOOL_NAME):
        self._search_tool_name = search_tool_name

    def answer_sources(self, messages: list[BaseMessage], index: int) -> list[Source]:
        return self.confirmed_sources(messages[index].text, self.found_sources(messages[: index + 1]))

    @staticmethod
    def confirmed_sources(answer: str, found: list[Source]) -> list[Source]:
        confirmed: list[Source] = []
        for source in CitationFormat.parse_all(answer):
            if source in found and source not in confirmed:
                confirmed.append(source)
        return confirmed

    def found_sources(self, messages: list[BaseMessage]) -> list[Source]:
        turn_start = 0
        for index, message in enumerate(messages[:-1]):
            if isinstance(message, AIMessage) and not message.tool_calls:
                turn_start = index + 1
        found: list[Source] = []
        for message in messages[turn_start:]:
            if isinstance(message, ToolMessage) and message.name == self._search_tool_name:
                for source in message.artifact or []:
                    if source not in found:
                        found.append(source)
        return found
