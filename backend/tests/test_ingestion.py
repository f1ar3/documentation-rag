import pytest

from app.rag.ingestion import DocumentPart, IngestionError, UnsupportedFormatError, extract_parts, load_and_split
from tests.fakes import make_docx, make_pdf

SIZE, OVERLAP = 1000, 200


def split(path, name=None):
    return load_and_split(path, name or path.name, SIZE, OVERLAP)


def test_pdf_pages_are_one_based(tmp_path):
    p = make_pdf(tmp_path / "test.pdf", ["Пункт 1. Отпуск 28 дней.", "Пункт 2. Командировка."])
    chunks = split(p)
    first = next(c for c in chunks if "28 дней" in c.page_content)
    second = next(c for c in chunks if "Командировка" in c.page_content)
    assert first.metadata["page"] == 1
    assert second.metadata["page"] == 2
    assert first.metadata["section"] is None
    assert first.metadata["source"] == "test.pdf"
    assert set(first.metadata) == {"source", "page", "section", "chunk_index"}


def test_long_text_split_with_overlap(tmp_path):
    text = " ".join(f"слово{i}" for i in range(450))
    p = make_pdf(tmp_path / "long.pdf", [text])
    chunks = split(p)
    assert len(chunks) >= 3
    assert all(len(c.page_content) <= 1000 for c in chunks)
    assert [c.metadata["chunk_index"] for c in chunks] == list(range(len(chunks)))


def test_docx_sections_and_table(tmp_path):
    p = make_docx(
        tmp_path / "t.docx",
        [
            ("h1", "1. Общие положения"),
            ("p", "Текст."),
            ("h1", "3. Суточные"),
            ("table", "Город|Сумма;Москва|1500 руб."),
        ],
    )
    chunks = split(p)
    c = next(c for c in chunks if "1500 руб." in c.page_content)
    assert c.metadata["section"] == "3. Суточные"
    assert c.metadata["page"] is None
    assert c.page_content.startswith("3. Суточные")
    assert "Москва | 1500 руб." in c.page_content


def test_docx_without_headings(tmp_path):
    p = make_docx(tmp_path / "t.docx", [("p", "Просто текст."), ("p", "Ещё абзац.")])
    chunks = split(p)
    assert chunks
    assert all(c.metadata["section"] is None for c in chunks)


def test_docx_heading_levels_use_latest_heading(tmp_path):
    p = make_docx(
        tmp_path / "t.docx",
        [("h1", "Раздел"), ("h2", "Подраздел"), ("p", "Содержимое.")],
    )
    c = split(p)[0]
    assert c.metadata["section"] == "Подраздел"


def test_md_sections(tmp_path):
    p = tmp_path / "a.md"
    p.write_text("# Удалёнка\n## Оборудование\nНоутбук выдаётся.\n", encoding="utf-8")
    chunks = split(p)
    c = next(c for c in chunks if "Ноутбук" in c.page_content)
    assert c.metadata["section"] == "Оборудование"
    assert c.metadata["page"] is None
    assert c.page_content == "Оборудование\nНоутбук выдаётся."


def test_heading_with_quotes_normalized(tmp_path):
    p = tmp_path / "a.md"
    p.write_text('## Правило "чистого стола" [v2]\nУбирайте стол.\n', encoding="utf-8")
    c = split(p)[0]
    assert c.metadata["section"] == "Правило 'чистого стола' v2"


def test_md_long_section_chunks_fit_with_prefix(tmp_path):
    body = " ".join(f"слово{i}" for i in range(400))
    p = tmp_path / "a.md"
    p.write_text(f"# Большой раздел\n{body}\n", encoding="utf-8")
    chunks = split(p)
    assert len(chunks) >= 2
    assert all(len(c.page_content) <= 1000 for c in chunks)
    assert all(c.page_content.startswith("Большой раздел\n") for c in chunks)
    assert [c.metadata["chunk_index"] for c in chunks] == list(range(len(chunks)))


@pytest.mark.parametrize("encoding", ["utf-8", "cp1251"])
def test_txt_utf8_and_cp1251(tmp_path, encoding):
    phrase = "Отпуск предоставляется на 28 календарных дней"
    p = tmp_path / "faq.txt"
    p.write_bytes(phrase.encode(encoding))
    chunks = split(p)
    assert phrase in chunks[0].page_content
    assert chunks[0].metadata["page"] is None and chunks[0].metadata["section"] is None


def test_extension_is_case_insensitive(tmp_path):
    p = tmp_path / "x.TXT"
    p.write_text("Привет, мир", encoding="utf-8")
    assert split(p)


def test_unsupported_extension(tmp_path):
    p = tmp_path / "notes.doc"
    p.write_bytes(b"x")
    with pytest.raises(UnsupportedFormatError) as e:
        split(p)
    assert "PDF, DOCX, MD, TXT" in str(e.value)
    assert isinstance(e.value, IngestionError)


def _pdf_blank(tmp_path):
    return make_pdf(tmp_path / "scan.pdf", [""])


def _raw(name, data):
    def build(tmp_path):
        p = tmp_path / name
        p.write_bytes(data)
        return p

    return build


@pytest.mark.parametrize(
    "build",
    [
        _pdf_blank,
        _raw("bad.pdf", b"not a pdf"),
        _raw("bad.docx", b"garbage"),
        _raw("empty.txt", b""),
        _raw("bin.txt", b"\x00\x01"),
        _raw("empty.md", b"  \n"),
    ],
)
def test_empty_inputs_raise(tmp_path, build):
    p = build(tmp_path)
    with pytest.raises(IngestionError) as e:
        split(p)
    assert p.name in str(e.value)
    assert "Не удалось извлечь текст" in str(e.value)


def _ex_pdf(tmp_path):
    p = make_pdf(tmp_path / "a.pdf", ["Первая страница.", "Вторая страница."])
    return p, [
        DocumentPart(page=1, section=None, text="Первая страница."),
        DocumentPart(page=2, section=None, text="Вторая страница."),
    ]


def _ex_docx(tmp_path):
    p = make_docx(
        tmp_path / "b.docx",
        [
            ("p", "Вступление."),
            ("h1", "1. Общие положения"),
            ("p", "Текст."),
            ("h1", "3. Суточные"),
            ("table", "Город|Сумма;Москва|1500 руб."),
        ],
    )
    return p, [
        DocumentPart(page=None, section=None, text="Вступление."),
        DocumentPart(page=None, section="1. Общие положения", text="Текст."),
        DocumentPart(page=None, section="3. Суточные", text="Город | Сумма\nМосква | 1500 руб."),
    ]


def _ex_md(tmp_path):
    p = tmp_path / "c.md"
    p.write_text("# Удалёнка\nКратко.\n## Оборудование\nНоутбук **выдаётся**.\n", encoding="utf-8")
    return p, [
        DocumentPart(page=None, section="Удалёнка", text="Кратко."),
        DocumentPart(page=None, section="Оборудование", text="Ноутбук **выдаётся**."),
    ]


def _ex_txt(tmp_path):
    p = tmp_path / "d.txt"
    p.write_text("Строка 1\n\nСтрока 2\n", encoding="utf-8")
    return p, [DocumentPart(page=None, section=None, text="Строка 1\n\nСтрока 2\n")]


@pytest.mark.parametrize("build", [_ex_pdf, _ex_docx, _ex_md, _ex_txt])
def test_extract_parts_formats(tmp_path, build):
    path, expected = build(tmp_path)
    parts = extract_parts(path, path.name)
    assert [(p.page, p.section) for p in parts] == [(e.page, e.section) for e in expected]
    assert [p.text.strip() for p in parts] == [e.text.strip() for e in expected]


@pytest.mark.parametrize(
    "build",
    [
        _pdf_blank,
        _raw("bad.pdf", b"not a pdf"),
        _raw("bad.docx", b"garbage"),
        _raw("empty.txt", b""),
        _raw("bin.txt", b"\x00\x01"),
        _raw("empty.md", b"  \n"),
    ],
)
def test_extract_parts_empty_inputs_raise(tmp_path, build):
    p = build(tmp_path)
    with pytest.raises(IngestionError) as e:
        extract_parts(p, p.name)
    assert "Не удалось извлечь текст" in str(e.value)


def test_extract_parts_unsupported(tmp_path):
    p = tmp_path / "notes.doc"
    p.write_bytes(b"x")
    with pytest.raises(UnsupportedFormatError):
        extract_parts(p, p.name)


def _md_parts(tmp_path, content):
    p = tmp_path / "doc.md"
    p.write_text(content, encoding="utf-8")
    return [(x.section, x.text) for x in extract_parts(p, p.name)]


@pytest.mark.parametrize(
    "content, expected",
    [
        # заголовки внутри блоков кода остаются текстом
        ("# A\n```\n# not heading\n```\nafter", [("A", "```\n# not heading\n```\nafter")]),
        ("# A\n~~~\n# not heading\n~~~\nafter", [("A", "~~~\n# not heading\n~~~\nafter")]),
        # пустые строки и отступы сохраняются
        ("# A\nline1\n\n\n    indented\n\nline2", [("A", "line1\n\n\n    indented\n\nline2")]),
        # #### остаётся в тексте, раздел - самый глубокий из #/##/###
        (
            "# A\n## B\n### C\n#### D\nbody",
            [("C", "#### D\nbody")],
        ),
        # у текста до первого заголовка нет раздела
        ("intro\n# A\nbody", [(None, "intro"), ("A", "body")]),
        # #хэштег - не заголовок
        ("# A\n#hashtag text", [("A", "#hashtag text")]),
        # закрывающие ## удаляются из заголовка
        ("# Title ##\nbody", [("Title", "body")]),
        # setext-заголовки не считаются заголовками
        ("Title\n=====\nbody\n\nSub\n---\nmore", [(None, "Title\n=====\nbody\n\nSub\n---\nmore")]),
    ],
)
def test_md_splitter(tmp_path, content, expected):
    assert _md_parts(tmp_path, content) == expected


def test_md_empty_heading_keeps_parent_section(tmp_path):
    assert _md_parts(tmp_path, "# A\n## \nbody") == [("A", "body")]
