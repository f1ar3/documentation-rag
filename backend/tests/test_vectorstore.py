from pathlib import Path

import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.rag.vectorstore import DocumentInfo, DocumentStore, SearchHit


@pytest.fixture
def store(tmp_path: Path) -> DocumentStore:
    return DocumentStore(tmp_path, DeterministicFakeEmbedding(size=64))


def make_chunks(source: str, count: int, page: int | None = None, section: str | None = None) -> list[Document]:
    return [
        Document(
            page_content=f"Текст чанка {index} документа {source}",
            metadata={"source": source, "page": page, "section": section, "chunk_index": index},
        )
        for index in range(count)
    ]


def single_chunk(text: str, source: str = "a.pdf", page: int | None = 1, section: str | None = None) -> Document:
    return Document(page_content=text, metadata={"source": source, "page": page, "section": section, "chunk_index": 0})


class FailingEmbeddings(DeterministicFakeEmbedding):
    def embed_documents(self, texts):
        raise RuntimeError("embedding failed")


def test_add_and_list(store: DocumentStore):
    assert store.add("a.pdf", make_chunks("a.pdf", 3)) == 3
    assert store.add("b.pdf", make_chunks("b.pdf", 2)) == 2
    assert store.list_documents() == [DocumentInfo("a.pdf", 3), DocumentInfo("b.pdf", 2)]


def test_readd_replaces_without_duplicates(store: DocumentStore):
    store.add("a.pdf", make_chunks("a.pdf", 3))
    store.add("a.pdf", make_chunks("a.pdf", 1))
    assert store.list_documents() == [DocumentInfo("a.pdf", 1)]


def test_delete(store: DocumentStore):
    store.add("a.pdf", make_chunks("a.pdf", 3))
    assert store.delete("a.pdf") is True
    assert store.delete("a.pdf") is False
    assert store.list_documents() == []


def test_search_returns_hits_with_metadata(store: DocumentStore):
    chunks = [
        single_chunk("Первый текст", "a.pdf", page=2),
        single_chunk("Второй текст", "b.docx", page=None, section="Раздел"),
    ]
    store.add("a.pdf", chunks[:1])
    store.add("b.docx", chunks[1:])
    hits = store.search("текст", limit=2)
    assert len(hits) == 2
    assert all(isinstance(hit, SearchHit) and hit.text for hit in hits)
    assert {(hit.source, hit.page, hit.section) for hit in hits} == {
        ("a.pdf", 2, None),
        ("b.docx", None, "Раздел"),
    }
    assert chunks[0].metadata["section"] is None
    assert chunks[1].metadata["page"] is None


def test_search_hit_converts_to_source():
    hit = SearchHit(source="a.pdf", page=2, section=None, text="текст")
    assert hit.to_source() == {"source": "a.pdf", "page": 2, "section": None}


def test_search_empty_store(store: DocumentStore):
    assert store.search("что угодно", 5) == []


def test_persists_between_instances(tmp_path: Path):
    embeddings = DeterministicFakeEmbedding(size=64)
    DocumentStore(tmp_path, embeddings).add("a.pdf", make_chunks("a.pdf", 2))
    assert DocumentStore(tmp_path, embeddings).list_documents() == [DocumentInfo("a.pdf", 2)]


def test_failed_readd_keeps_old_document(tmp_path: Path):
    DocumentStore(tmp_path, DeterministicFakeEmbedding(size=64)).add("a.pdf", make_chunks("a.pdf", 3))
    broken_store = DocumentStore(tmp_path, FailingEmbeddings(size=64))
    with pytest.raises(RuntimeError):
        broken_store.add("a.pdf", make_chunks("a.pdf", 2))
    assert broken_store.list_documents() == [DocumentInfo("a.pdf", 3)]


def test_readd_fewer_chunks_removes_stale(store: DocumentStore):
    store.add("a.pdf", make_chunks("a.pdf", 3))
    store.add("a.pdf", [single_chunk("Новый единственный текст")])
    assert store.list_documents() == [DocumentInfo("a.pdf", 1)]
    assert [hit.text for hit in store.search("текст", limit=5)] == ["Новый единственный текст"]


def test_failed_readd_keeps_bm25_on_old_chunks(tmp_path: Path):
    old_chunks = [single_chunk("Старый текст с термином ZORBLAX")]
    new_chunks = [single_chunk("Новый текст с термином FLUMMOX")]
    DocumentStore(tmp_path, DeterministicFakeEmbedding(size=64)).add("a.pdf", old_chunks)
    broken_store = DocumentStore(tmp_path, FailingEmbeddings(size=64))
    with pytest.raises(RuntimeError):
        broken_store.add("a.pdf", new_chunks)
    assert [hit.text for hit in broken_store.search("ZORBLAX", 3)] == [old_chunks[0].page_content]
    assert all("FLUMMOX" not in hit.text for hit in broken_store.search("FLUMMOX", 3))


def test_chunks_stored_with_chunk_id(store: DocumentStore):
    store.add("a.pdf", make_chunks("a.pdf", 2))
    metadatas = store._chroma.get(include=["metadatas"])["metadatas"]
    assert sorted(metadata["chunk_id"] for metadata in metadatas) == ["a.pdf::0", "a.pdf::1"]
