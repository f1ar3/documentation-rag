import logging
import os
import re
import tempfile
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.config import Settings
from app.ingestion import (
    SUPPORTED_EXTENSIONS,
    DocumentPart,
    IngestionError,
    UnsupportedFormatError,
    extract_parts,
    load_and_split,
)
from app.vectorstore import DocumentStore

logger = logging.getLogger(__name__)

MAX_NAME_BYTES = 200
_READ_CHUNK = 1024 * 1024
_PCT_CONTROL_RE = re.compile(r"%[01][0-9A-Fa-f]")
_REMOVED_NAME_CHARS = str.maketrans("", "", '"[]')


class DocumentError(Exception):
    """Ошибка работы с документом; текст готов к показу пользователю."""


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
    """Не удалось построить эмбеддинги или записать индекс; исходная ошибка в __cause__."""


@dataclass(frozen=True)
class StoredDocument:
    name: str
    path: Path


_locks_guard = threading.Lock()
_name_locks: dict[str, threading.Lock] = {}


def _lock_for(name: str) -> threading.Lock:
    """Одна блокировка на имя документа: загрузка и удаление одного файла не идут параллельно."""
    with _locks_guard:
        return _name_locks.setdefault(name, threading.Lock())


def safe_file_name(filename: str | None) -> str:
    filename = unicodedata.normalize("NFC", filename or "")
    filename = _PCT_CONTROL_RE.sub("", filename)
    name = Path(filename.replace("%22", '"').replace("\\", "/")).name
    name = name.translate(_REMOVED_NAME_CHARS)
    return "".join(c for c in name if not unicodedata.category(c).startswith("C")).strip()


def _read_limited(stream: BinaryIO, limit: int) -> bytes | None:
    """Содержимое файла или None, если он больше `limit` байт (лишнее не читается)."""
    data = bytearray()
    while chunk := stream.read(_READ_CHUNK):
        data += chunk
        if len(data) > limit:
            return None
    return bytes(data)


def _rollback_index(settings: Settings, store: DocumentStore, name: str, final_path: Path, had_previous: bool) -> None:
    """После неудачного переноса файла возвращает индекс в соответствие с диском."""
    try:
        if had_previous:
            store.add(name, load_and_split(final_path, name, settings.chunk_size, settings.chunk_overlap))
        else:
            store.delete(name)
    except Exception:
        logger.exception("Не удалось откатить индекс документа %s после ошибки сохранения файла", name)


def ingest(settings: Settings, store: DocumentStore, raw_name: str | None, stream: BinaryIO) -> tuple[str, int]:
    """Индексирует файл и сохраняет оригинал. Возвращает имя документа и число чанков."""
    name = safe_file_name(raw_name)
    suffix = Path(name).suffix.lower()
    if not name or suffix not in SUPPORTED_EXTENSIONS:
        raise InvalidDocumentError(str(UnsupportedFormatError(name or (raw_name or ""))))
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        raise InvalidDocumentError(f"Слишком длинное имя файла {name[:50]}...: максимум {MAX_NAME_BYTES} байт")

    data = _read_limited(stream, settings.max_upload_mb * 1024 * 1024)
    if data is None:
        raise DocumentTooLargeError(f"Файл {name} больше {settings.max_upload_mb} МБ")

    # Файл попадает в uploads только после обновления индекса. При ошибке разбора или эмбеддингов
    # прежняя версия остаётся нетронутой, а при ошибке переноса индекс откатывается.
    final_path = settings.uploads_dir / name
    with _lock_for(name), tempfile.TemporaryDirectory(dir=settings.data_dir) as tmp:
        had_previous = final_path.exists()
        tmp_path = Path(tmp) / f"upload{suffix}"
        tmp_path.write_bytes(data)
        try:
            chunks = load_and_split(tmp_path, name, settings.chunk_size, settings.chunk_overlap)
        except IngestionError as exc:
            raise InvalidDocumentError(str(exc)) from exc
        try:
            count = store.add(name, chunks)
        except Exception as exc:
            raise IndexingError(name) from exc
        try:
            os.replace(tmp_path, final_path)
        except OSError as exc:
            _rollback_index(settings, store, name, final_path, had_previous)
            raise DocumentSaveError(f"Не удалось сохранить файл {name}") from exc
    return name, count


def find_stored(settings: Settings, store: DocumentStore, raw_name: str) -> StoredDocument:
    """Проиндексированный документ, оригинал которого лежит в uploads. Имя нормализуется как при загрузке."""
    name = safe_file_name(raw_name)
    uploads = settings.uploads_dir.resolve()
    path = (uploads / name).resolve() if name else uploads
    known = name and name in {d.name for d in store.list()}
    if not known or path.parent != uploads or not path.is_file():
        raise DocumentNotFoundError(f"Документ {name or raw_name} не найден")
    return StoredDocument(name, path)


def read_parts(document: StoredDocument) -> list[DocumentPart]:
    try:
        return extract_parts(document.path, document.name)
    except IngestionError as exc:
        raise UnreadableDocumentError(str(exc)) from exc


def delete(settings: Settings, store: DocumentStore, raw_name: str) -> None:
    name = safe_file_name(raw_name)
    with _lock_for(name):
        if not name or not store.delete(name):
            raise DocumentNotFoundError(f"Документ {name or raw_name} не найден")
        (settings.uploads_dir / name).unlink(missing_ok=True)
