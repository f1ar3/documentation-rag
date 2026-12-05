import logging
import os
import re
import tempfile
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.core.config import Settings
from app.rag.ingestion import DocumentPart, IngestionError, IngestionPipeline, UnsupportedFormatError
from app.rag.vectorstore import DocumentInfo, DocumentStore

logger = logging.getLogger(__name__)


class DocumentError(Exception):
    pass


class InvalidDocumentError(DocumentError):
    pass


class DocumentTooLargeError(DocumentError):
    pass


class DocumentNotFoundError(DocumentError):
    pass


class UnreadableDocumentError(DocumentError):
    pass


class DocumentSaveError(DocumentError):
    pass


class IndexingError(DocumentError):
    pass


@dataclass(frozen=True)
class StoredDocument:
    name: str
    path: Path

    @property
    def format(self) -> str:
        return self.path.suffix.lower().lstrip(".")


@dataclass(frozen=True)
class IngestedDocument:
    name: str
    chunks: int


class FileNameSanitizer:
    MAX_NAME_BYTES = 200
    _PERCENT_CONTROL_RE = re.compile(r"%[01][0-9A-Fa-f]")
    _REMOVED_CHARACTERS = str.maketrans("", "", '"[]')

    def sanitize(self, raw_name: str | None) -> str:
        name = unicodedata.normalize("NFC", raw_name or "")
        name = self._PERCENT_CONTROL_RE.sub("", name)
        name = Path(name.replace("%22", '"').replace("\\", "/")).name
        name = name.translate(self._REMOVED_CHARACTERS)
        return "".join(character for character in name if not unicodedata.category(character).startswith("C")).strip()

    def is_too_long(self, name: str) -> bool:
        return len(name.encode("utf-8")) > self.MAX_NAME_BYTES


class NameLocks:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def for_name(self, name: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(name, threading.Lock())


class DocumentService:
    _READ_BLOCK_SIZE = 1024 * 1024

    def __init__(
        self,
        settings: Settings,
        store: DocumentStore,
        pipeline: IngestionPipeline,
        sanitizer: FileNameSanitizer | None = None,
    ):
        self._settings = settings
        self._store = store
        self._pipeline = pipeline
        self._sanitizer = sanitizer or FileNameSanitizer()
        self._locks = NameLocks()

    def list_documents(self) -> list[DocumentInfo]:
        return self._store.list_documents()

    def ingest(self, raw_name: str | None, stream: BinaryIO) -> IngestedDocument:
        name = self._validated_name(raw_name)
        max_bytes = self._settings.max_upload_mb * 1024 * 1024
        data = self._read_limited(stream, max_bytes)
        if data is None:
            raise DocumentTooLargeError(f"Файл {name} больше {self._settings.max_upload_mb} МБ")

        final_path = self._settings.uploads_dir / name
        with self._locks.for_name(name), tempfile.TemporaryDirectory(dir=self._settings.data_dir) as temp_dir:
            had_previous = final_path.exists()
            temp_path = Path(temp_dir) / f"upload{final_path.suffix.lower()}"
            temp_path.write_bytes(data)
            chunk_count = self._index(name, temp_path)
            try:
                os.replace(temp_path, final_path)
            except OSError as error:
                self._rollback_index(name, final_path, had_previous)
                raise DocumentSaveError(f"Не удалось сохранить файл {name}") from error
        return IngestedDocument(name, chunk_count)

    def find_stored(self, raw_name: str) -> StoredDocument:
        name = self._sanitizer.sanitize(raw_name)
        uploads_dir = self._settings.uploads_dir.resolve()
        path = (uploads_dir / name).resolve() if name else uploads_dir
        is_indexed = bool(name) and any(document.name == name for document in self._store.list_documents())
        if not is_indexed or path.parent != uploads_dir or not path.is_file():
            raise DocumentNotFoundError(f"Документ {name or raw_name} не найден")
        return StoredDocument(name, path)

    def read_parts(self, document: StoredDocument) -> list[DocumentPart]:
        try:
            return self._pipeline.extract_parts(document.path, document.name)
        except IngestionError as error:
            raise UnreadableDocumentError(str(error)) from error

    def delete(self, raw_name: str) -> None:
        name = self._sanitizer.sanitize(raw_name)
        with self._locks.for_name(name):
            if not name or not self._store.delete(name):
                raise DocumentNotFoundError(f"Документ {name or raw_name} не найден")
            (self._settings.uploads_dir / name).unlink(missing_ok=True)

    def _validated_name(self, raw_name: str | None) -> str:
        name = self._sanitizer.sanitize(raw_name)
        if not name or not self._pipeline.is_supported(name):
            raise InvalidDocumentError(str(UnsupportedFormatError(name or (raw_name or ""))))
        if self._sanitizer.is_too_long(name):
            raise InvalidDocumentError(
                f"Слишком длинное имя файла {name[:50]}...: максимум {self._sanitizer.MAX_NAME_BYTES} байт"
            )
        return name

    def _index(self, name: str, path: Path) -> int:
        try:
            chunks = self._pipeline.load_and_split(path, name)
        except IngestionError as error:
            raise InvalidDocumentError(str(error)) from error
        try:
            return self._store.add(name, chunks)
        except Exception as error:
            raise IndexingError(name) from error

    def _rollback_index(self, name: str, final_path: Path, had_previous: bool) -> None:
        try:
            if had_previous:
                self._store.add(name, self._pipeline.load_and_split(final_path, name))
            else:
                self._store.delete(name)
        except Exception:
            logger.exception("Не удалось откатить индекс документа %s после ошибки сохранения файла", name)

    def _read_limited(self, stream: BinaryIO, limit: int) -> bytes | None:
        data = bytearray()
        while block := stream.read(self._READ_BLOCK_SIZE):
            data += block
            if len(data) > limit:
                return None
        return bytes(data)
