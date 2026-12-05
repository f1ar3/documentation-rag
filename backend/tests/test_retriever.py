from pathlib import Path

import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import DeterministicFakeEmbedding

from app.rag.retriever import RussianTokenizer, ScoredBM25Retriever
from app.rag.vectorstore import DocumentStore

tokenize = RussianTokenizer()


@pytest.fixture
def store(tmp_path: Path) -> DocumentStore:
    return DocumentStore(tmp_path, DeterministicFakeEmbedding(size=64))


def make_chunks(source: str, texts: list[str]) -> list[Document]:
    return [
        Document(
            page_content=text,
            metadata={"source": source, "page": None, "section": None, "chunk_index": index},
        )
        for index, text in enumerate(texts)
    ]


def noise(count: int = 30) -> list[str]:
    return [f"Общие положения номер {index} о порядке работы подразделения {index * 7}" for index in range(count)]


def test_russian_tokenizer():
    tokens = tokenize("Отпуска по п. 3.2 - 1500 руб.")
    assert "3.2" in tokens
    assert "1500" in tokens
    assert tokenize("отпуск")[0] in tokens
    assert tokenize("отпуск") == tokenize("отпуска")
    assert "1,5" in tokenize("доплата 1,5 раза")


def test_exact_term_found_by_bm25(store: DocumentStore):
    store.add("noise.txt", make_chunks("noise.txt", noise()))
    store.add("secret.txt", make_chunks("secret.txt", ["Служебный код доступа QX-7781 выдаётся в IT"]))
    hits = store.search("QX-7781", 5)
    assert hits[0].source == "secret.txt"


def test_morphology(store: DocumentStore):
    store.add("noise.txt", make_chunks("noise.txt", noise()))
    store.add("leave.txt", make_chunks("leave.txt", ["Ежегодный оплачиваемый отпуск составляет 28 дней"]))
    hits = store.search("сколько дней отпуска", 5)
    assert any(hit.source == "leave.txt" for hit in hits)


def test_bm25_updates_on_add_and_delete(store: DocumentStore):
    store.add("noise.txt", make_chunks("noise.txt", noise()))
    store.add("a.txt", make_chunks("a.txt", ["Уникальный термин ZORBLAX упомянут здесь"]))
    assert store.search("ZORBLAX", 3)[0].source == "a.txt"
    store.delete("a.txt")
    assert all(hit.source != "a.txt" for hit in store.search("ZORBLAX", 5))
    store.add("b.txt", make_chunks("b.txt", ["Другой уникальный термин FLUMMOX описан тут"]))
    assert store.search("FLUMMOX", 3)[0].source == "b.txt"


def test_bm25_restored_after_restart(tmp_path: Path):
    embeddings = DeterministicFakeEmbedding(size=64)
    first_store = DocumentStore(tmp_path, embeddings)
    first_store.add("noise.txt", make_chunks("noise.txt", noise()))
    first_store.add("a.txt", make_chunks("a.txt", ["Редкий термин GRIBBLE в документе"]))
    restarted_store = DocumentStore(tmp_path, embeddings)
    assert restarted_store.search("GRIBBLE", 3)[0].source == "a.txt"


def test_search_empty_store_still_empty(store: DocumentStore):
    assert store.search("что угодно", 5) == []


def test_hybrid_returns_at_most_limit_and_no_duplicates(store: DocumentStore):
    store.add("noise.txt", make_chunks("noise.txt", noise()))
    hits = store.search("общие положения порядок", 3)
    assert len(hits) <= 3
    keys = [(hit.source, hit.text) for hit in hits]
    assert len(keys) == len(set(keys))


def test_bm25_single_chunk_corpus(store: DocumentStore):
    store.add("one.txt", make_chunks("one.txt", ["Код доступа QX-7781 выдаётся в IT"]))
    assert [hit.source for hit in store.search("QX-7781", 5)] == ["one.txt"]
    assert len(store._bm25.invoke("QX-7781")) == 1


def test_bm25_two_chunk_corpus(store: DocumentStore):
    store.add("a.txt", make_chunks("a.txt", ["Код доступа QX-7781 выдаётся в IT", "Совсем другой текст"]))
    assert store.search("QX-7781", 5)[0].text.startswith("Код доступа")
    assert [chunk.page_content[:11] for chunk in store._bm25.invoke("QX-7781")] == ["Код доступа"]


def test_bm25_term_in_half_of_chunks():
    chunks = [
        Document(page_content=text, metadata={"chunk_id": str(index)})
        for index, text in enumerate(["alpha beta", "alpha gamma", "delta", "epsilon"])
    ]
    bm25 = ScoredBM25Retriever.build(chunks, tokenize, candidates=10)
    assert [chunk.page_content for chunk in bm25.invoke("alpha")] == ["alpha beta", "alpha gamma"]


def test_legacy_chunk_without_chunk_id(tmp_path: Path):
    embeddings = DeterministicFakeEmbedding(size=64)
    legacy_store = DocumentStore(tmp_path, embeddings)
    legacy_store._chroma.add_documents(
        [
            Document(
                page_content="Старый чанк с термином LEGACYTERM",
                metadata={"source": "old.txt", "page": 0, "section": "", "chunk_index": 0},
            )
        ],
        ids=["old.txt::0"],
    )
    store = DocumentStore(tmp_path, embeddings)
    assert [hit.source for hit in store.search("LEGACYTERM", 5)] == ["old.txt"]
