import pytest

from app.rag.ingestion import (
    DocumentChunker,
    DocumentLoader,
    DocumentPart,
    EmptyDocumentError,
    IngestionError,
    IngestionPipeline,
    UnsupportedFormatError,
)
from tests.fakes import make_docx, make_pdf

CHUNK_SIZE, CHUNK_OVERLAP = 1000, 200
pipeline = IngestionPipeline.create(CHUNK_SIZE, CHUNK_OVERLAP)


def split(path, name=None):
    return pipeline.load_and_split(path, name or path.name)


def extract_parts(path):
    return pipeline.extract_parts(path, path.name)


def test_pdf_pages_are_one_based(tmp_path):
    path = make_pdf(tmp_path / "test.pdf", ["Пункт 1. Отпуск 28 дней.", "Пункт 2. Командировка."])
    chunks = split(path)
    first = next(chunk for chunk in chunks if "28 дней" in chunk.page_content)
    second = next(chunk for chunk in chunks if "Командировка" in chunk.page_content)
    assert first.metadata["page"] == 1
    assert second.metadata["page"] == 2
    assert first.metadata["section"] is None
    assert first.metadata["source"] == "test.pdf"
    assert set(first.metadata) == {"source", "page", "section", "chunk_index"}


def test_long_text_split_with_overlap(tmp_path):
    text = " ".join(f"слово{index}" for index in range(450))
    path = make_pdf(tmp_path / "long.pdf", [text])
    chunks = split(path)
    assert len(chunks) >= 3
    assert all(len(chunk.page_content) <= 1000 for chunk in chunks)
    assert [chunk.metadata["chunk_index"] for chunk in chunks] == list(range(len(chunks)))


def test_docx_sections_and_table(tmp_path):
    path = make_docx(
        tmp_path / "t.docx",
        [
            ("h1", "1. Общие положения"),
            ("p", "Текст."),
            ("h1", "3. Суточные"),
            ("table", "Город|Сумма;Москва|1500 руб."),
        ],
    )
    chunks = split(path)
    table_chunk = next(chunk for chunk in chunks if "1500 руб." in chunk.page_content)
    assert table_chunk.metadata["section"] == "3. Суточные"
    assert table_chunk.metadata["page"] is None
    assert table_chunk.page_content.startswith("3. Суточные")
    assert "Москва | 1500 руб." in table_chunk.page_content


def test_docx_without_headings(tmp_path):
    path = make_docx(tmp_path / "t.docx", [("p", "Просто текст."), ("p", "Ещё абзац.")])
    chunks = split(path)
    assert chunks
    assert all(chunk.metadata["section"] is None for chunk in chunks)


def test_docx_heading_levels_use_latest_heading(tmp_path):
    path = make_docx(
        tmp_path / "t.docx",
        [("h1", "Раздел"), ("h2", "Подраздел"), ("p", "Содержимое.")],
    )
    assert split(path)[0].metadata["section"] == "Подраздел"


def test_md_sections(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("# Удалёнка\n## Оборудование\nНоутбук выдаётся.\n", encoding="utf-8")
    chunks = split(path)
    laptop_chunk = next(chunk for chunk in chunks if "Ноутбук" in chunk.page_content)
    assert laptop_chunk.metadata["section"] == "Оборудование"
    assert laptop_chunk.metadata["page"] is None
    assert laptop_chunk.page_content == "Оборудование\nНоутбук выдаётся."


def test_heading_with_quotes_normalized(tmp_path):
    path = tmp_path / "a.md"
    path.write_text('## Правило "чистого стола" [v2]\nУбирайте стол.\n', encoding="utf-8")
    assert split(path)[0].metadata["section"] == "Правило 'чистого стола' v2"


def test_md_long_section_chunks_fit_with_prefix(tmp_path):
    body = " ".join(f"слово{index}" for index in range(400))
    path = tmp_path / "a.md"
    path.write_text(f"# Большой раздел\n{body}\n", encoding="utf-8")
    chunks = split(path)
    assert len(chunks) >= 2
    assert all(len(chunk.page_content) <= 1000 for chunk in chunks)
    assert all(chunk.page_content.startswith("Большой раздел\n") for chunk in chunks)
    assert [chunk.metadata["chunk_index"] for chunk in chunks] == list(range(len(chunks)))


@pytest.mark.parametrize("encoding", ["utf-8", "cp1251"])
def test_txt_utf8_and_cp1251(tmp_path, encoding):
    phrase = "Отпуск предоставляется на 28 календарных дней"
    path = tmp_path / "faq.txt"
    path.write_bytes(phrase.encode(encoding))
    chunks = split(path)
    assert phrase in chunks[0].page_content
    assert chunks[0].metadata["page"] is None and chunks[0].metadata["section"] is None


def test_extension_is_case_insensitive(tmp_path):
    path = tmp_path / "x.TXT"
    path.write_text("Привет, мир", encoding="utf-8")
    assert split(path)


def test_unsupported_extension(tmp_path):
    path = tmp_path / "notes.doc"
    path.write_bytes(b"x")
    with pytest.raises(UnsupportedFormatError) as raised:
        split(path)
    assert "PDF, DOCX, MD, TXT" in str(raised.value)
    assert isinstance(raised.value, IngestionError)


def test_loader_reports_supported_formats():
    loader = DocumentLoader.default()
    assert all(loader.is_supported(name) for name in ("a.pdf", "b.DOCX", "c.md", "d.txt"))
    assert not loader.is_supported("e.doc")


def test_chunker_keeps_part_metadata():
    chunker = DocumentChunker(chunk_size=1000, chunk_overlap=200)
    parts = [DocumentPart(page=3, section=None, text="Текст"), DocumentPart(page=None, section="Раздел", text="Ещё")]
    chunks = chunker.split(parts, "a.pdf")
    assert [chunk.page_content for chunk in chunks] == ["Текст", "Раздел\nЕщё"]
    assert [(chunk.metadata["page"], chunk.metadata["section"]) for chunk in chunks] == [(3, None), (None, "Раздел")]


def _blank_pdf(tmp_path):
    return make_pdf(tmp_path / "scan.pdf", [""])


def _raw_file(name, data):
    def build(tmp_path):
        path = tmp_path / name
        path.write_bytes(data)
        return path

    return build


EMPTY_INPUTS = [
    _blank_pdf,
    _raw_file("bad.pdf", b"not a pdf"),
    _raw_file("bad.docx", b"garbage"),
    _raw_file("empty.txt", b""),
    _raw_file("bin.txt", b"\x00\x01"),
    _raw_file("empty.md", b"  \n"),
]


@pytest.mark.parametrize("build", EMPTY_INPUTS)
def test_empty_inputs_raise(tmp_path, build):
    path = build(tmp_path)
    with pytest.raises(EmptyDocumentError) as raised:
        split(path)
    assert path.name in str(raised.value)
    assert "Не удалось извлечь текст" in str(raised.value)


def _pdf_example(tmp_path):
    path = make_pdf(tmp_path / "a.pdf", ["Первая страница.", "Вторая страница."])
    return path, [
        DocumentPart(page=1, section=None, text="Первая страница."),
        DocumentPart(page=2, section=None, text="Вторая страница."),
    ]


def _docx_example(tmp_path):
    path = make_docx(
        tmp_path / "b.docx",
        [
            ("p", "Вступление."),
            ("h1", "1. Общие положения"),
            ("p", "Текст."),
            ("h1", "3. Суточные"),
            ("table", "Город|Сумма;Москва|1500 руб."),
        ],
    )
    return path, [
        DocumentPart(page=None, section=None, text="Вступление."),
        DocumentPart(page=None, section="1. Общие положения", text="Текст."),
        DocumentPart(page=None, section="3. Суточные", text="Город | Сумма\nМосква | 1500 руб."),
    ]


def _md_example(tmp_path):
    path = tmp_path / "c.md"
    path.write_text("# Удалёнка\nКратко.\n## Оборудование\nНоутбук **выдаётся**.\n", encoding="utf-8")
    return path, [
        DocumentPart(page=None, section="Удалёнка", text="Кратко."),
        DocumentPart(page=None, section="Оборудование", text="Ноутбук **выдаётся**."),
    ]


def _txt_example(tmp_path):
    path = tmp_path / "d.txt"
    path.write_text("Строка 1\n\nСтрока 2\n", encoding="utf-8")
    return path, [DocumentPart(page=None, section=None, text="Строка 1\n\nСтрока 2\n")]


@pytest.mark.parametrize("build", [_pdf_example, _docx_example, _md_example, _txt_example])
def test_extract_parts_formats(tmp_path, build):
    path, expected = build(tmp_path)
    parts = extract_parts(path)
    assert [(part.page, part.section) for part in parts] == [(part.page, part.section) for part in expected]
    assert [part.text.strip() for part in parts] == [part.text.strip() for part in expected]


@pytest.mark.parametrize("build", EMPTY_INPUTS)
def test_extract_parts_empty_inputs_raise(tmp_path, build):
    path = build(tmp_path)
    with pytest.raises(IngestionError) as raised:
        extract_parts(path)
    assert "Не удалось извлечь текст" in str(raised.value)


def test_extract_parts_unsupported(tmp_path):
    path = tmp_path / "notes.doc"
    path.write_bytes(b"x")
    with pytest.raises(UnsupportedFormatError):
        extract_parts(path)


def _markdown_sections(tmp_path, content):
    path = tmp_path / "doc.md"
    path.write_text(content, encoding="utf-8")
    return [(part.section, part.text) for part in extract_parts(path)]


@pytest.mark.parametrize(
    "content, expected",
    [
        ("# A\n```\n# not heading\n```\nafter", [("A", "```\n# not heading\n```\nafter")]),
        ("# A\n~~~\n# not heading\n~~~\nafter", [("A", "~~~\n# not heading\n~~~\nafter")]),
        ("# A\nline1\n\n\n    indented\n\nline2", [("A", "line1\n\n\n    indented\n\nline2")]),
        ("# A\n## B\n### C\n#### D\nbody", [("C", "#### D\nbody")]),
        ("intro\n# A\nbody", [(None, "intro"), ("A", "body")]),
        ("# A\n#hashtag text", [("A", "#hashtag text")]),
        ("# Title ##\nbody", [("Title", "body")]),
        ("Title\n=====\nbody\n\nSub\n---\nmore", [(None, "Title\n=====\nbody\n\nSub\n---\nmore")]),
    ],
    ids=[
        "backtick-fence",
        "tilde-fence",
        "blank-lines-and-indent",
        "deep-heading-stays-text",
        "intro-without-section",
        "hashtag-is-not-heading",
        "closing-hashes-removed",
        "setext-is-not-heading",
    ],
)
def test_md_splitter(tmp_path, content, expected):
    assert _markdown_sections(tmp_path, content) == expected


def test_md_empty_heading_keeps_parent_section(tmp_path):
    assert _markdown_sections(tmp_path, "# A\n## \nbody") == [("A", "body")]
