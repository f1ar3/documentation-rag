import re
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from docx import Document as DocxDocument
from docx.table import Table
from docx.text.paragraph import Paragraph
from langchain_community.document_loaders import PyPDFLoader
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter


class IngestionError(ValueError):
    pass


class UnsupportedFormatError(IngestionError):
    def __init__(self, source_name: str):
        super().__init__(f"Формат файла {source_name} не поддерживается. Допустимы: PDF, DOCX, MD, TXT")


class EmptyDocumentError(IngestionError):
    def __init__(self, source_name: str):
        super().__init__(
            f"Не удалось извлечь текст из {source_name}: файл пустой, повреждён или это скан без текстового слоя"
        )


@dataclass(frozen=True)
class DocumentPart:
    page: int | None
    section: str | None
    text: str


class _SectionCollector:
    def __init__(self) -> None:
        self._parts: list[DocumentPart] = []
        self._section: str | None = None
        self._lines: list[str] = []

    def add_line(self, line: str) -> None:
        self._lines.append(line)

    def start_section(self, title: str | None) -> None:
        self._flush()
        self._section = title

    def finish(self) -> list[DocumentPart]:
        self._flush()
        return self._parts

    def _flush(self) -> None:
        text = "\n".join(self._lines).strip()
        if text:
            self._parts.append(DocumentPart(page=None, section=self._section, text=text))
        self._lines.clear()


class DocumentReader(ABC):
    extensions: ClassVar[tuple[str, ...]]

    def read(self, path: Path, source_name: str) -> list[DocumentPart]:
        try:
            parts = self._read_parts(path)
        except Exception as error:
            raise EmptyDocumentError(source_name) from error
        return [part for part in parts if part.text.strip()]

    @abstractmethod
    def _read_parts(self, path: Path) -> list[DocumentPart]: ...

    @staticmethod
    def _normalize_heading(title: str) -> str:
        return title.replace('"', "'").replace("[", "").replace("]", "").strip()


class PdfReader(DocumentReader):
    extensions = (".pdf",)

    def _read_parts(self, path: Path) -> list[DocumentPart]:
        pages = PyPDFLoader(str(path)).load()
        return [
            DocumentPart(page=int(page.metadata.get("page", 0)) + 1, section=None, text=page.page_content)
            for page in pages
        ]


class DocxReader(DocumentReader):
    extensions = (".docx",)
    _HEADING_STYLE_PREFIXES = ("Heading", "Заголовок")

    def _read_parts(self, path: Path) -> list[DocumentPart]:
        document = DocxDocument(str(path))
        collector = _SectionCollector()
        for element in document.element.body.iterchildren():
            tag = element.tag.rsplit("}", 1)[-1]
            if tag == "p":
                paragraph = Paragraph(element, document)
                text = paragraph.text.strip()
                if self._is_heading(paragraph):
                    collector.start_section(self._normalize_heading(text) or None)
                elif text:
                    collector.add_line(text)
            elif tag == "tbl":
                for row in Table(element, document).rows:
                    cells = [cell.text.strip() for cell in row.cells]
                    if any(cells):
                        collector.add_line(" | ".join(cells))
        return collector.finish()

    def _is_heading(self, paragraph: Paragraph) -> bool:
        style_name = paragraph.style.name if paragraph.style is not None else None
        return (style_name or "").startswith(self._HEADING_STYLE_PREFIXES)


class TextFileReader(DocumentReader, ABC):
    @staticmethod
    def _read_text(path: Path) -> str:
        data = path.read_bytes()
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1251")
        if "\x00" in text:
            raise ValueError("binary file")
        return text


class MarkdownReader(TextFileReader):
    extensions = (".md",)
    _HEADING_MARKS = ("### ", "## ", "# ")
    _FENCES = ("```", "~~~")
    _CLOSING_HASHES_RE = re.compile(r"(^|\s)#+$")

    def _read_parts(self, path: Path) -> list[DocumentPart]:
        collector = _SectionCollector()
        fence: str | None = None
        for line in self._read_text(path).splitlines():
            stripped = line.strip()
            if fence is None:
                heading = self._heading(line)
                if heading is not None:
                    title = self._normalize_heading(heading)
                    if title:
                        collector.start_section(title)
                    continue
                fence = next((marker for marker in self._FENCES if stripped.startswith(marker)), None)
            elif stripped.startswith(fence):
                fence = None
            collector.add_line(line)
        return collector.finish()

    def _heading(self, line: str) -> str | None:
        stripped = line.strip()
        for mark in self._HEADING_MARKS:
            if stripped.startswith(mark) or stripped == mark.strip():
                return self._CLOSING_HASHES_RE.sub("", stripped[len(mark) :].strip()).strip()
        return None


class PlainTextReader(TextFileReader):
    extensions = (".txt",)

    def _read_parts(self, path: Path) -> list[DocumentPart]:
        return [DocumentPart(page=None, section=None, text=self._read_text(path))]


class DocumentLoader:
    def __init__(self, readers: Iterable[DocumentReader]):
        self._readers = {extension: reader for reader in readers for extension in reader.extensions}

    @classmethod
    def default(cls) -> "DocumentLoader":
        return cls([PdfReader(), DocxReader(), MarkdownReader(), PlainTextReader()])

    def is_supported(self, source_name: str) -> bool:
        return Path(source_name).suffix.lower() in self._readers

    def extract_parts(self, path: Path, source_name: str) -> list[DocumentPart]:
        reader = self._readers.get(Path(source_name).suffix.lower())
        if reader is None:
            raise UnsupportedFormatError(source_name)
        parts = reader.read(path, source_name)
        if not parts:
            raise EmptyDocumentError(source_name)
        return parts


class DocumentChunker:
    _MIN_BODY_SIZE = 50

    def __init__(self, chunk_size: int, chunk_overlap: int):
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap

    def split(self, parts: list[DocumentPart], source_name: str) -> list[Document]:
        chunks: list[Document] = []
        for part in parts:
            for content in self._split_part(part):
                metadata = {
                    "source": source_name,
                    "page": part.page,
                    "section": part.section,
                    "chunk_index": len(chunks),
                }
                chunks.append(Document(page_content=content, metadata=metadata))
        return chunks

    def _split_part(self, part: DocumentPart) -> list[str]:
        prefix = f"{part.section}\n" if part.section else ""
        size = max(self._chunk_size - len(prefix), self._MIN_BODY_SIZE)
        overlap = min(self._chunk_overlap, size // 4) if size < self._chunk_size else self._chunk_overlap
        splitter = RecursiveCharacterTextSplitter(chunk_size=size, chunk_overlap=overlap)
        return [prefix + piece for piece in splitter.split_text(part.text) if piece.strip()]


class IngestionPipeline:
    def __init__(self, loader: DocumentLoader, chunker: DocumentChunker):
        self._loader = loader
        self._chunker = chunker

    @classmethod
    def create(cls, chunk_size: int, chunk_overlap: int) -> "IngestionPipeline":
        return cls(DocumentLoader.default(), DocumentChunker(chunk_size, chunk_overlap))

    def is_supported(self, source_name: str) -> bool:
        return self._loader.is_supported(source_name)

    def extract_parts(self, path: Path, source_name: str) -> list[DocumentPart]:
        return self._loader.extract_parts(path, source_name)

    def load_and_split(self, path: Path, source_name: str) -> list[Document]:
        chunks = self._chunker.split(self.extract_parts(path, source_name), source_name)
        if not chunks:
            raise EmptyDocumentError(source_name)
        return chunks
