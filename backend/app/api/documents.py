from urllib.parse import quote

from fastapi import APIRouter, Response, UploadFile
from fastapi.responses import FileResponse

from app.api.dependencies import DocumentServiceDep

router = APIRouter(prefix="/documents")

_MEDIA_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "md": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
}


@router.get("")
def list_documents(documents: DocumentServiceDep) -> dict[str, list[dict[str, object]]]:
    return {
        "documents": [
            {"name": document.name, "chunks": document.chunks} for document in documents.list_documents()
        ]
    }


@router.post("")
def upload_documents(documents: DocumentServiceDep, files: list[UploadFile]) -> dict[str, list[dict[str, object]]]:
    uploaded = [documents.ingest(upload.filename, upload.file) for upload in files]
    return {"documents": [{"name": document.name, "chunks": document.chunks} for document in uploaded]}


@router.delete("/{name}", status_code=204)
def delete_document(documents: DocumentServiceDep, name: str) -> Response:
    documents.delete(name)
    return Response(status_code=204)


@router.get("/{name}/content")
def document_content(documents: DocumentServiceDep, name: str) -> dict[str, object]:
    document = documents.find_stored(name)
    parts = documents.read_parts(document)
    return {
        "name": document.name,
        "format": document.format,
        "parts": [{"page": part.page, "section": part.section, "text": part.text} for part in parts],
    }


@router.get("/{name}/file")
def document_file(documents: DocumentServiceDep, name: str) -> FileResponse:
    document = documents.find_stored(name)
    disposition = "inline" if document.format == "pdf" else "attachment"
    return FileResponse(
        document.path,
        media_type=_MEDIA_TYPES[document.format],
        headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(document.name, safe='')}"},
    )
