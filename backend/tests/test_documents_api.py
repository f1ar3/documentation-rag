import unicodedata
from urllib.parse import quote

from fastapi.testclient import TestClient
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.core.config import Settings
from app.main import create_app
from tests.fakes import ScriptedChatModel, make_docx, make_pdf

LONG_TEXT = (
    "Сотрудник имеет право на ежегодный оплачиваемый отпуск продолжительностью двадцать восемь календарных дней. "
) * 3


def uploads(settings):
    return sorted(path.name for path in settings.uploads_dir.iterdir())


def post(client, *files):
    return client.post("/api/documents", files=[("files", file) for file in files])


def test_upload_each_format(client, tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [LONG_TEXT])
    docx = make_docx(tmp_path / "b.docx", [("h1", "Раздел"), ("p", LONG_TEXT)])
    response = post(
        client,
        ("a.pdf", pdf.read_bytes()),
        ("b.docx", docx.read_bytes()),
        ("c.md", ("# Заголовок\n\n" + LONG_TEXT).encode()),
        ("d.txt", LONG_TEXT.encode()),
    )
    assert response.status_code == 200
    documents = response.json()["documents"]
    assert [document["name"] for document in documents] == ["a.pdf", "b.docx", "c.md", "d.txt"]
    assert all(document["chunks"] >= 1 for document in documents)


def test_upload_list_delete(client, keyed_settings, tmp_path):
    pdf = make_pdf(tmp_path / "regl.pdf", [LONG_TEXT * 8, LONG_TEXT * 8])
    response = post(client, ("regl.pdf", pdf.read_bytes()))
    assert response.status_code == 200
    assert response.json()["documents"][0]["chunks"] >= 2
    assert "regl.pdf" in [document["name"] for document in client.get("/api/documents").json()["documents"]]
    assert client.delete("/api/documents/regl.pdf").status_code == 204
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []


def test_upload_path_traversal_and_cyrillic(client, keyed_settings, tmp_path):
    docx = make_docx(tmp_path / "x.docx", [("h1", "Отпуск"), ("p", LONG_TEXT)])
    before = set(tmp_path.rglob("*"))
    response = post(client, ("../../evil/Положение об отпусках.docx", docx.read_bytes()))
    assert response.status_code == 200
    assert response.json()["documents"][0]["name"] == "Положение об отпусках.docx"
    assert uploads(keyed_settings) == ["Положение об отпусках.docx"]
    assert not (tmp_path.parent / "evil").exists()
    assert not (tmp_path / "evil").exists()
    assert all(path.is_relative_to(tmp_path) for path in tmp_path.rglob("*") if path not in before)


def test_upload_unsupported(client, keyed_settings):
    response = post(client, ("old.doc", b"abc"), ("image.png", b"abc"))
    assert response.status_code == 400
    assert "не поддерживается" in response.json()["detail"]
    assert uploads(keyed_settings) == []
    response = post(client, ("image.png", b"abc"))
    assert response.status_code == 400
    assert uploads(keyed_settings) == []


def test_upload_scan_pdf(client, keyed_settings, tmp_path):
    pdf = make_pdf(tmp_path / "scan.pdf", [""])
    response = post(client, ("scan.pdf", pdf.read_bytes()))
    assert response.status_code == 400
    assert "скан без текстового слоя" in response.json()["detail"]
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []


def test_upload_too_large(tmp_path):
    settings = Settings(data_dir=tmp_path, google_api_key="k", max_upload_mb=1, _env_file=None)
    app = create_app(
        settings, embeddings=DeterministicFakeEmbedding(size=64), chat_model=ScriptedChatModel(responses=[])
    )
    with TestClient(app) as test_client:
        response = post(test_client, ("big.txt", b"a" * int(1.5 * 1024 * 1024)))
    assert response.status_code == 413
    assert response.json()["detail"] == "Файл big.txt больше 1 МБ"
    assert uploads(settings) == []


def test_delete_unknown(client):
    response = client.delete("/api/documents/nope.pdf")
    assert response.status_code == 404
    assert response.json()["detail"] == "Документ nope.pdf не найден"


def test_upload_name_with_comma_kept(client, tmp_path):
    pdf = make_pdf(tmp_path / "p.pdf", [LONG_TEXT])
    response = post(client, ("Положение, ред. 2.pdf", pdf.read_bytes()))
    assert response.status_code == 200
    assert response.json()["documents"][0]["name"] == "Положение, ред. 2.pdf"


def test_upload_name_sanitized(client, keyed_settings):
    response = post(client, ('"a[1].txt', LONG_TEXT.encode()))
    assert response.status_code == 200
    assert response.json()["documents"][0]["name"] == "a1.txt"
    assert uploads(keyed_settings) == ["a1.txt"]


def test_failed_reupload_keeps_previous_file(client, keyed_settings, tmp_path):
    assert post(client, ("a.pdf", make_pdf(tmp_path / "a.pdf", [LONG_TEXT]).read_bytes())).status_code == 200
    bad = post(client, ("a.pdf", make_pdf(tmp_path / "s.pdf", [""]).read_bytes()))
    assert bad.status_code == 400
    assert uploads(keyed_settings) == ["a.pdf"]
    assert [document["name"] for document in client.get("/api/documents").json()["documents"]] == ["a.pdf"]


def test_embedding_error_is_classified(keyed_settings):
    class Boom(DeterministicFakeEmbedding):
        def embed_documents(self, texts):
            raise RuntimeError("secret trace")

    app = create_app(keyed_settings, embeddings=Boom(size=64), chat_model=ScriptedChatModel(responses=[]))
    with TestClient(app) as test_client:
        response = post(test_client, ("a.txt", LONG_TEXT.encode()))
    assert response.status_code == 502
    assert response.json()["detail"] == "Ошибка обращения к Gemini API: RuntimeError"
    assert uploads(keyed_settings) == []


def test_container_services_populated(client):
    container = client.app.state.container
    assert container.configured
    assert container.services is not None
    assert container.services.store is not None
    assert container.services.documents is not None
    assert container.services.chat is not None


def test_upload_too_long_name(client, keyed_settings):
    response = post(client, ("я" * 150 + ".txt", LONG_TEXT.encode()))
    assert response.status_code == 400
    assert "Слишком длинное имя файла" in response.json()["detail"]
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []
    service_files = ("uploads", "chroma", "checkpoints.sqlite")
    assert [path.name for path in keyed_settings.data_dir.iterdir() if path.name not in service_files] == []


def test_upload_name_control_chars_stripped(client, keyed_settings):
    response = post(client, ("a\tb.txt", LONG_TEXT.encode()))
    assert response.status_code == 200
    assert response.json()["documents"][0]["name"] == "ab.txt"
    assert uploads(keyed_settings) == ["ab.txt"]


def test_upload_move_failure_rolls_back(client, keyed_settings, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("app.services.documents.os.replace", boom)
    response = post(client, ("a.txt", LONG_TEXT.encode()))
    assert response.status_code == 400
    assert "Не удалось сохранить файл" in response.json()["detail"]
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []


def test_upload_without_key_503(tmp_settings):
    with TestClient(create_app(tmp_settings)) as test_client:
        response = post(test_client, ("a.txt", b"abc"))
    assert response.status_code == 503
    assert response.json()["detail"] == "Не задан GOOGLE_API_KEY"


def test_reupload_move_failure_keeps_previous_document(client, keyed_settings, monkeypatch):
    assert post(client, ("a.txt", "старый текст".encode())).status_code == 200

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("app.services.documents.os.replace", boom)
    response = post(client, ("a.txt", "новый текст".encode()))
    assert response.status_code == 400
    assert "Не удалось сохранить файл" in response.json()["detail"]
    assert [document["name"] for document in client.get("/api/documents").json()["documents"]] == ["a.txt"]
    assert (keyed_settings.uploads_dir / "a.txt").read_text(encoding="utf-8") == "старый текст"
    hits = client.app.state.container.services.store.search("текст", 5)
    assert hits and all("старый" in hit.text for hit in hits)


def test_upload_nfd_name_normalized_to_nfc(client, keyed_settings):
    nfc = "Отчёт за май.txt"
    nfd = unicodedata.normalize("NFD", nfc)
    assert nfd != nfc
    response = post(client, (nfd, LONG_TEXT.encode()))
    assert response.status_code == 200
    assert response.json()["documents"][0]["name"] == nfc
    assert uploads(keyed_settings) == [nfc]
    assert [document["name"] for document in client.get("/api/documents").json()["documents"]] == [nfc]


def test_delete_nfd_name_normalized_to_nfc(client, keyed_settings):
    nfc = "Отчёт за май.txt"
    assert post(client, (nfc, LONG_TEXT.encode())).status_code == 200
    response = client.delete(f"/api/documents/{unicodedata.normalize('NFD', nfc)}")
    assert response.status_code == 204
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []


def test_document_content_endpoint(client, tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [LONG_TEXT, "Вторая страница."])
    blocks = [("h1", "1. Отпуск"), ("p", LONG_TEXT), ("h1", "2. Командировки"), ("p", "Суточные.")]
    docx = make_docx(tmp_path / "b.docx", blocks)
    assert post(client, ("a.pdf", pdf.read_bytes()), ("Положение.docx", docx.read_bytes())).status_code == 200

    response = client.get("/api/documents/a.pdf/content")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "a.pdf"
    assert body["format"] == "pdf"
    assert [part["page"] for part in body["parts"]] == [1, 2]
    assert body["parts"][0]["section"] is None
    assert "двадцать восемь" in body["parts"][0]["text"]

    response = client.get(f"/api/documents/{quote('Положение.docx')}/content")
    assert response.status_code == 200
    body = response.json()
    assert body["format"] == "docx"
    assert [part["section"] for part in body["parts"]] == ["1. Отпуск", "2. Командировки"]
    assert all(part["page"] is None for part in body["parts"])
    assert body["parts"][1]["text"] == "Суточные."


def test_document_content_md_and_txt(client):
    markdown_file = ("c.md", "# Заголовок\nТекст **жирный**.\n".encode())
    assert post(client, markdown_file, ("d.txt", "Строка\nещё".encode())).status_code == 200
    markdown_content = client.get("/api/documents/c.md/content").json()
    assert markdown_content["format"] == "md"
    assert markdown_content["parts"] == [{"page": None, "section": "Заголовок", "text": "Текст **жирный**."}]
    text_content = client.get("/api/documents/d.txt/content").json()
    assert text_content["format"] == "txt"
    assert text_content["parts"] == [{"page": None, "section": None, "text": "Строка\nещё"}]


def test_document_content_nfd_name(client):
    nfc = "Отчёт.txt"
    assert post(client, (nfc, LONG_TEXT.encode())).status_code == 200
    response = client.get(f"/api/documents/{quote(unicodedata.normalize('NFD', nfc))}/content")
    assert response.status_code == 200
    assert response.json()["name"] == nfc


def test_document_content_unknown_404(client):
    response = client.get("/api/documents/nope.pdf/content")
    assert response.status_code == 404
    assert response.json()["detail"] == "Документ nope.pdf не найден"


def test_document_content_file_missing_on_disk_404(client, keyed_settings):
    assert post(client, ("a.txt", LONG_TEXT.encode())).status_code == 200
    (keyed_settings.uploads_dir / "a.txt").unlink()
    response = client.get("/api/documents/a.txt/content")
    assert response.status_code == 404
    assert response.json()["detail"] == "Документ a.txt не найден"
    assert client.get("/api/documents/a.txt/file").status_code == 404


def test_document_content_not_indexed_file_404(client, keyed_settings):
    (keyed_settings.uploads_dir / "stray.txt").write_text(LONG_TEXT, encoding="utf-8")
    assert client.get("/api/documents/stray.txt/content").status_code == 404
    assert client.get("/api/documents/stray.txt/file").status_code == 404


def test_document_content_traversal_404(client, keyed_settings):
    (keyed_settings.data_dir / "secret.txt").write_text("секрет", encoding="utf-8")
    for path in ("..%2F..%2Fetc%2Fpasswd", "..%2Fsecret.txt", "%2E%2E"):
        for kind in ("content", "file"):
            response = client.get(f"/api/documents/{path}/{kind}")
            assert response.status_code == 404, (path, kind)
            assert "секрет" not in response.text


def test_document_content_ingestion_error_422(client, keyed_settings):
    assert post(client, ("a.txt", LONG_TEXT.encode())).status_code == 200
    (keyed_settings.uploads_dir / "a.txt").write_bytes(b"")
    response = client.get("/api/documents/a.txt/content")
    assert response.status_code == 422
    assert "Не удалось извлечь текст из a.txt" in response.json()["detail"]


def test_document_content_without_key_503(tmp_settings):
    with TestClient(create_app(tmp_settings)) as test_client:
        for kind in ("content", "file"):
            response = test_client.get(f"/api/documents/a.txt/{kind}")
            assert response.status_code == 503
            assert response.json()["detail"] == "Не задан GOOGLE_API_KEY"


def test_document_file_pdf_inline(client, tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [LONG_TEXT])
    assert post(client, ("a.pdf", pdf.read_bytes())).status_code == 200
    response = client.get("/api/documents/a.pdf/file")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.content == pdf.read_bytes()


def test_document_file_docx_attachment(client, tmp_path):
    docx = make_docx(tmp_path / "b.docx", [("p", LONG_TEXT)])
    assert post(client, ("b.docx", docx.read_bytes())).status_code == 200
    response = client.get("/api/documents/b.docx/file")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert response.headers["content-disposition"].startswith("attachment")


def test_document_file_md_type(client):
    assert post(client, ("c.md", ("# Т\n" + LONG_TEXT).encode())).status_code == 200
    response = client.get("/api/documents/c.md/file")
    assert response.headers["content-type"] == "text/markdown; charset=utf-8"
    assert response.headers["content-disposition"].startswith("attachment")


def test_document_file_txt_attachment_cyrillic(client):
    name = "Вопросы и ответы.txt"
    assert post(client, (name, LONG_TEXT.encode())).status_code == 200
    response = client.get(f"/api/documents/{quote(name)}/file")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment")
    assert f"filename*=UTF-8''{quote(name)}" in disposition
    assert response.content == LONG_TEXT.encode()
