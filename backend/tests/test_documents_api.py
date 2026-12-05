import unicodedata
from urllib.parse import quote

from fastapi.testclient import TestClient
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.core.config import Settings
from app.main import create_app
from tests.fakes import ScriptedChatModel, make_docx, make_pdf

LONG = (
    "Сотрудник имеет право на ежегодный оплачиваемый отпуск продолжительностью двадцать восемь календарных дней. "
) * 3


def uploads(settings):
    return sorted(p.name for p in settings.uploads_dir.iterdir())


def post(client, *files):
    return client.post("/api/documents", files=[("files", f) for f in files])


def test_upload_each_format(client, tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [LONG])
    docx = make_docx(tmp_path / "b.docx", [("h1", "Раздел"), ("p", LONG)])
    resp = post(
        client,
        ("a.pdf", pdf.read_bytes()),
        ("b.docx", docx.read_bytes()),
        ("c.md", ("# Заголовок\n\n" + LONG).encode()),
        ("d.txt", LONG.encode()),
    )
    assert resp.status_code == 200
    docs = resp.json()["documents"]
    assert [d["name"] for d in docs] == ["a.pdf", "b.docx", "c.md", "d.txt"]
    assert all(d["chunks"] >= 1 for d in docs)


def test_upload_list_delete(client, keyed_settings, tmp_path):
    pdf = make_pdf(tmp_path / "regl.pdf", [LONG * 8, LONG * 8])
    resp = post(client, ("regl.pdf", pdf.read_bytes()))
    assert resp.status_code == 200
    assert resp.json()["documents"][0]["chunks"] >= 2
    assert "regl.pdf" in [d["name"] for d in client.get("/api/documents").json()["documents"]]
    assert client.delete("/api/documents/regl.pdf").status_code == 204
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []


def test_upload_path_traversal_and_cyrillic(client, keyed_settings, tmp_path):
    docx = make_docx(tmp_path / "x.docx", [("h1", "Отпуск"), ("p", LONG)])
    before = {p for p in tmp_path.rglob("*")}
    resp = post(client, ("../../evil/Положение об отпусках.docx", docx.read_bytes()))
    assert resp.status_code == 200
    assert resp.json()["documents"][0]["name"] == "Положение об отпусках.docx"
    assert uploads(keyed_settings) == ["Положение об отпусках.docx"]
    assert not (tmp_path.parent / "evil").exists()
    assert not (tmp_path / "evil").exists()
    assert all(p.is_relative_to(tmp_path) for p in tmp_path.rglob("*") if p not in before)


def test_upload_unsupported(client, keyed_settings):
    resp = post(client, ("old.doc", b"abc"), ("image.png", b"abc"))
    assert resp.status_code == 400
    assert "не поддерживается" in resp.json()["detail"]
    assert uploads(keyed_settings) == []
    resp = post(client, ("image.png", b"abc"))
    assert resp.status_code == 400
    assert uploads(keyed_settings) == []


def test_upload_scan_pdf(client, keyed_settings, tmp_path):
    pdf = make_pdf(tmp_path / "scan.pdf", [""])
    resp = post(client, ("scan.pdf", pdf.read_bytes()))
    assert resp.status_code == 400
    assert "скан без текстового слоя" in resp.json()["detail"]
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []


def test_upload_too_large(tmp_path):
    settings = Settings(data_dir=tmp_path, google_api_key="k", max_upload_mb=1, _env_file=None)
    app = create_app(
        settings, embeddings=DeterministicFakeEmbedding(size=64), chat_model=ScriptedChatModel(responses=[])
    )
    with TestClient(app) as c:
        resp = post(c, ("big.txt", b"a" * int(1.5 * 1024 * 1024)))
    assert resp.status_code == 413
    assert resp.json()["detail"] == "Файл big.txt больше 1 МБ"
    assert uploads(settings) == []


def test_delete_unknown(client):
    resp = client.delete("/api/documents/nope.pdf")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Документ nope.pdf не найден"


def test_upload_name_with_comma_kept(client, tmp_path):
    pdf = make_pdf(tmp_path / "p.pdf", [LONG])
    resp = post(client, ("Положение, ред. 2.pdf", pdf.read_bytes()))
    assert resp.status_code == 200
    assert resp.json()["documents"][0]["name"] == "Положение, ред. 2.pdf"


def test_upload_name_sanitized(client, keyed_settings):
    resp = post(client, ('"a[1].txt', LONG.encode()))
    assert resp.status_code == 200
    assert resp.json()["documents"][0]["name"] == "a1.txt"
    assert uploads(keyed_settings) == ["a1.txt"]


def test_failed_reupload_keeps_previous_file(client, keyed_settings, tmp_path):
    assert post(client, ("a.pdf", make_pdf(tmp_path / "a.pdf", [LONG]).read_bytes())).status_code == 200
    bad = post(client, ("a.pdf", make_pdf(tmp_path / "s.pdf", [""]).read_bytes()))
    assert bad.status_code == 400
    assert uploads(keyed_settings) == ["a.pdf"]
    assert [d["name"] for d in client.get("/api/documents").json()["documents"]] == ["a.pdf"]


def test_embedding_error_is_classified(keyed_settings):
    class Boom(DeterministicFakeEmbedding):
        def embed_documents(self, texts):
            raise RuntimeError("secret trace")

    app = create_app(keyed_settings, embeddings=Boom(size=64), chat_model=ScriptedChatModel(responses=[]))
    with TestClient(app) as c:
        resp = post(c, ("a.txt", LONG.encode()))
    assert resp.status_code == 502
    assert resp.json()["detail"] == "Ошибка обращения к Gemini API: RuntimeError"
    assert uploads(keyed_settings) == []


def test_app_state_populated(client):
    assert client.app.state.store is not None
    assert client.app.state.agent is not None
    assert client.app.state.settings is not None


def test_upload_too_long_name(client, keyed_settings):
    resp = post(client, ("я" * 150 + ".txt", LONG.encode()))
    assert resp.status_code == 400
    assert "Слишком длинное имя файла" in resp.json()["detail"]
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []
    service_files = ("uploads", "chroma", "checkpoints.sqlite")
    assert [p.name for p in keyed_settings.data_dir.iterdir() if p.name not in service_files] == []


def test_upload_name_control_chars_stripped(client, keyed_settings):
    resp = post(client, ("a\tb.txt", LONG.encode()))
    assert resp.status_code == 200
    assert resp.json()["documents"][0]["name"] == "ab.txt"
    assert uploads(keyed_settings) == ["ab.txt"]


def test_upload_move_failure_rolls_back(client, keyed_settings, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("app.services.documents.os.replace", boom)
    resp = post(client, ("a.txt", LONG.encode()))
    assert resp.status_code == 400
    assert "Не удалось сохранить файл" in resp.json()["detail"]
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []


def test_upload_without_key_503(tmp_settings):
    with TestClient(create_app(tmp_settings)) as c:
        resp = post(c, ("a.txt", b"abc"))
    assert resp.status_code == 503
    assert resp.json()["detail"] == "Не задан GOOGLE_API_KEY"


def test_reupload_move_failure_keeps_previous_document(client, keyed_settings, monkeypatch):
    assert post(client, ("a.txt", "старый текст".encode())).status_code == 200

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("app.services.documents.os.replace", boom)
    resp = post(client, ("a.txt", "новый текст".encode()))
    assert resp.status_code == 400
    assert "Не удалось сохранить файл" in resp.json()["detail"]
    assert [d["name"] for d in client.get("/api/documents").json()["documents"]] == ["a.txt"]
    assert (keyed_settings.uploads_dir / "a.txt").read_text(encoding="utf-8") == "старый текст"
    hits = client.app.state.store.search("текст", 5)
    assert hits and all("старый" in h.text for h in hits)


def test_upload_nfd_name_normalized_to_nfc(client, keyed_settings):
    nfc = "Отчёт за май.txt"
    nfd = unicodedata.normalize("NFD", nfc)  # в macOS "й" и "ё" приходят как буква + комбинируемый знак
    assert nfd != nfc
    resp = post(client, (nfd, LONG.encode()))
    assert resp.status_code == 200
    assert resp.json()["documents"][0]["name"] == nfc
    assert uploads(keyed_settings) == [nfc]
    assert [d["name"] for d in client.get("/api/documents").json()["documents"]] == [nfc]


def test_delete_nfd_name_normalized_to_nfc(client, keyed_settings):
    nfc = "Отчёт за май.txt"
    assert post(client, (nfc, LONG.encode())).status_code == 200
    resp = client.delete(f"/api/documents/{unicodedata.normalize('NFD', nfc)}")
    assert resp.status_code == 204
    assert client.get("/api/documents").json() == {"documents": []}
    assert uploads(keyed_settings) == []


def test_document_content_endpoint(client, tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [LONG, "Вторая страница."])
    blocks = [("h1", "1. Отпуск"), ("p", LONG), ("h1", "2. Командировки"), ("p", "Суточные.")]
    docx = make_docx(tmp_path / "b.docx", blocks)
    assert post(client, ("a.pdf", pdf.read_bytes()), ("Положение.docx", docx.read_bytes())).status_code == 200

    resp = client.get("/api/documents/a.pdf/content")
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "a.pdf"
    assert body["format"] == "pdf"
    assert [p["page"] for p in body["parts"]] == [1, 2]
    assert body["parts"][0]["section"] is None
    assert "двадцать восемь" in body["parts"][0]["text"]

    resp = client.get(f"/api/documents/{quote('Положение.docx')}/content")
    assert resp.status_code == 200
    body = resp.json()
    assert body["format"] == "docx"
    assert [p["section"] for p in body["parts"]] == ["1. Отпуск", "2. Командировки"]
    assert all(p["page"] is None for p in body["parts"])
    assert body["parts"][1]["text"] == "Суточные."


def test_document_content_md_and_txt(client):
    md = ("c.md", "# Заголовок\nТекст **жирный**.\n".encode())
    assert post(client, md, ("d.txt", "Строка\nещё".encode())).status_code == 200
    md = client.get("/api/documents/c.md/content").json()
    assert md["format"] == "md"
    assert md["parts"] == [{"page": None, "section": "Заголовок", "text": "Текст **жирный**."}]
    txt = client.get("/api/documents/d.txt/content").json()
    assert txt["format"] == "txt"
    assert txt["parts"] == [{"page": None, "section": None, "text": "Строка\nещё"}]


def test_document_content_nfd_name(client):
    nfc = "Отчёт.txt"
    assert post(client, (nfc, LONG.encode())).status_code == 200
    resp = client.get(f"/api/documents/{quote(unicodedata.normalize('NFD', nfc))}/content")
    assert resp.status_code == 200
    assert resp.json()["name"] == nfc


def test_document_content_unknown_404(client):
    resp = client.get("/api/documents/nope.pdf/content")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Документ nope.pdf не найден"


def test_document_content_file_missing_on_disk_404(client, keyed_settings):
    assert post(client, ("a.txt", LONG.encode())).status_code == 200
    (keyed_settings.uploads_dir / "a.txt").unlink()
    resp = client.get("/api/documents/a.txt/content")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Документ a.txt не найден"
    assert client.get("/api/documents/a.txt/file").status_code == 404


def test_document_content_not_indexed_file_404(client, keyed_settings):
    (keyed_settings.uploads_dir / "stray.txt").write_text(LONG, encoding="utf-8")
    assert client.get("/api/documents/stray.txt/content").status_code == 404
    assert client.get("/api/documents/stray.txt/file").status_code == 404


def test_document_content_traversal_404(client, keyed_settings):
    (keyed_settings.data_dir / "secret.txt").write_text("секрет", encoding="utf-8")
    for path in ("..%2F..%2Fetc%2Fpasswd", "..%2Fsecret.txt", "%2E%2E"):
        for kind in ("content", "file"):
            resp = client.get(f"/api/documents/{path}/{kind}")
            assert resp.status_code == 404, (path, kind)
            assert "секрет" not in resp.text


def test_document_content_ingestion_error_422(client, keyed_settings):
    assert post(client, ("a.txt", LONG.encode())).status_code == 200
    (keyed_settings.uploads_dir / "a.txt").write_bytes(b"")
    resp = client.get("/api/documents/a.txt/content")
    assert resp.status_code == 422
    assert "Не удалось извлечь текст из a.txt" in resp.json()["detail"]


def test_document_content_without_key_503(tmp_settings):
    with TestClient(create_app(tmp_settings)) as c:
        for kind in ("content", "file"):
            resp = c.get(f"/api/documents/a.txt/{kind}")
            assert resp.status_code == 503
            assert resp.json()["detail"] == "Не задан GOOGLE_API_KEY"


def test_document_file_pdf_inline(client, tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", [LONG])
    assert post(client, ("a.pdf", pdf.read_bytes())).status_code == 200
    resp = client.get("/api/documents/a.pdf/file")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.headers["content-disposition"].startswith("inline")
    assert resp.content == pdf.read_bytes()


def test_document_file_docx_attachment(client, tmp_path):
    docx = make_docx(tmp_path / "b.docx", [("p", LONG)])
    assert post(client, ("b.docx", docx.read_bytes())).status_code == 200
    resp = client.get("/api/documents/b.docx/file")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert resp.headers["content-disposition"].startswith("attachment")


def test_document_file_md_type(client):
    assert post(client, ("c.md", ("# Т\n" + LONG).encode())).status_code == 200
    resp = client.get("/api/documents/c.md/file")
    assert resp.headers["content-type"] == "text/markdown; charset=utf-8"
    assert resp.headers["content-disposition"].startswith("attachment")


def test_document_file_txt_attachment_cyrillic(client):
    name = "Вопросы и ответы.txt"
    assert post(client, (name, LONG.encode())).status_code == 200
    resp = client.get(f"/api/documents/{quote(name)}/file")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "text/plain; charset=utf-8"
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("attachment")
    assert f"filename*=UTF-8''{quote(name)}" in disposition
    assert resp.content == LONG.encode()
