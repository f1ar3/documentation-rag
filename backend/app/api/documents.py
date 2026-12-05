from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Response, UploadFile
from fastapi.responses import FileResponse

from app.api.dependencies import SettingsDep, StoreDep
from app.services import documents

router = APIRouter(prefix="/documents")

_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}

# Обработчики синхронные: FastAPI выполняет их в пуле потоков, и разбор файлов не блокирует цикл событий.


@router.get("")
def list_documents(store: StoreDep) -> dict[str, list[dict[str, object]]]:
    return {"documents": [{"name": d.name, "chunks": d.chunks} for d in store.list()]}


@router.post("")
def upload_documents(
    settings: SettingsDep, store: StoreDep, files: list[UploadFile]
) -> dict[str, list[dict[str, object]]]:
    result = []
    for upload in files:
        name, chunks = documents.ingest(settings, store, upload.filename, upload.file)
        result.append({"name": name, "chunks": chunks})
    return {"documents": result}


@router.delete("/{name}", status_code=204)
def delete_document(settings: SettingsDep, store: StoreDep, name: str) -> Response:
    documents.delete(settings, store, name)
    return Response(status_code=204)


@router.get("/{name}/content")
def document_content(settings: SettingsDep, store: StoreDep, name: str) -> dict[str, object]:
    document = documents.find_stored(settings, store, name)
    parts = documents.read_parts(document)
    return {
        "name": document.name,
        "format": Path(document.name).suffix.lower().lstrip("."),
        "parts": [{"page": p.page, "section": p.section, "text": p.text} for p in parts],
    }


@router.get("/{name}/file")
def document_file(settings: SettingsDep, store: StoreDep, name: str) -> FileResponse:
    document = documents.find_stored(settings, store, name)
    suffix = Path(document.name).suffix.lower()
    disposition = "inline" if suffix == ".pdf" else "attachment"
    return FileResponse(
        document.path,
        media_type=_MEDIA_TYPES[suffix],
        headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(document.name, safe='')}"},
    )
