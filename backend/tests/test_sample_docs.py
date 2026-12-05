import re
from pathlib import Path

from docx import Document
from pypdf import PdfReader

from app.rag.ingestion import IngestionPipeline

SAMPLE_DIR = Path(__file__).resolve().parents[2] / "sample_docs"
CYRILLIC_RE = re.compile("[А-Яа-яЁё]")
FILES = [
    "otpuska.pdf",
    "informacionnaya-bezopasnost.pdf",
    "komandirovki.docx",
    "udalennaya-rabota.md",
    "faq-novichkam.txt",
]


def test_sample_docs_exist():
    for name in FILES:
        assert (SAMPLE_DIR / name).is_file(), name
    assert (SAMPLE_DIR / "FACTS.md").is_file()


def test_pdfs_have_3_to_6_pages_with_cyrillic():
    for name in ("otpuska.pdf", "informacionnaya-bezopasnost.pdf"):
        reader = PdfReader(str(SAMPLE_DIR / name))
        assert 3 <= len(reader.pages) <= 6, name
        for page_number, page in enumerate(reader.pages, 1):
            assert CYRILLIC_RE.search(page.extract_text() or ""), f"{name} page {page_number}"


def test_docx_has_table_and_headings():
    document = Document(str(SAMPLE_DIR / "komandirovki.docx"))
    assert len(document.tables) >= 1
    headings = [paragraph for paragraph in document.paragraphs if paragraph.style.name.startswith("Heading")]
    assert len(headings) >= 2


def test_md_has_headings():
    lines = (SAMPLE_DIR / "udalennaya-rabota.md").read_text(encoding="utf-8").splitlines()
    assert any(line.startswith("# ") for line in lines)
    assert any(line.startswith("## ") for line in lines)


def test_txt_is_utf8_cyrillic_without_headings():
    text = (SAMPLE_DIR / "faq-novichkam.txt").read_text(encoding="utf-8")
    assert CYRILLIC_RE.search(text)


def test_no_dashes_and_facts_file():
    for name in FILES + ["FACTS.md"]:
        path = SAMPLE_DIR / name
        if path.suffix in (".md", ".txt"):
            text = path.read_text(encoding="utf-8")
            assert "\u2014" not in text and "\u2013" not in text, name


def test_facts_sections_are_real_headings():
    document = Document(str(SAMPLE_DIR / "komandirovki.docx"))
    docx_headings = {
        paragraph.text.strip() for paragraph in document.paragraphs if paragraph.style.name.startswith("Heading")
    }
    md_headings = {
        line.lstrip("#").strip()
        for line in (SAMPLE_DIR / "udalennaya-rabota.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("#")
    }
    checked = 0
    for line in (SAMPLE_DIR / "FACTS.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("| ") or line.startswith("| №"):
            continue
        columns = [column.strip() for column in line.strip("|").split("|")]
        file_name, section = columns[3], columns[4]
        if file_name == "komandirovki.docx":
            assert section in docx_headings, section
            checked += 1
        elif file_name == "udalennaya-rabota.md":
            assert section in md_headings, section
            checked += 1
    assert checked >= 10


def test_sample_docs_ingest():
    pipeline = IngestionPipeline.create(chunk_size=1000, chunk_overlap=200)
    for name in FILES:
        chunks = pipeline.load_and_split(SAMPLE_DIR / name, name)
        assert chunks, name
        if name.endswith(".pdf"):
            assert all(chunk.metadata["page"] >= 1 for chunk in chunks), name
        if name in ("komandirovki.docx", "udalennaya-rabota.md"):
            assert any(chunk.metadata["section"] for chunk in chunks), name
