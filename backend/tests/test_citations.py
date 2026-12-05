from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.rag.citations import CitationFormat, CitationVerifier, Source

verifier = CitationVerifier()


def make_source(source: str, page: int | None = None, section: str | None = None) -> Source:
    return {"source": source, "page": page, "section": section}


def test_confirmed_keeps_only_found():
    answer = "Отпуск 28 дней [otpuska.pdf, стр. 2]. Выдумка [otpuska.pdf, стр. 9]. Ещё [fake.pdf, стр. 1]."
    found = [make_source("otpuska.pdf", 2)]
    assert verifier.confirmed_sources(answer, found) == [make_source("otpuska.pdf", 2)]


def test_confirmed_all_three_forms():
    answer = (
        'Суточные 700 руб. [komandirovki.docx, раздел "3. Суточные"]. '
        "Пропуск выдают в первый день [faq-novichkam.txt]. "
        "Отпуск 28 дней [otpuska.PDF, стр. 1]. "
        'Выдумка [komandirovki.docx, раздел "Выдуманный"].'
    )
    found = [
        make_source("otpuska.PDF", 1),
        make_source("komandirovki.docx", section="3. Суточные"),
        make_source("faq-novichkam.txt"),
    ]
    assert verifier.confirmed_sources(answer, found) == [
        make_source("komandirovki.docx", section="3. Суточные"),
        make_source("faq-novichkam.txt"),
        make_source("otpuska.PDF", 1),
    ]


def test_format_and_parse_roundtrip():
    sources = (
        make_source("otpuska.pdf", 3),
        make_source("komandirovki.docx", section="3. Суточные"),
        make_source("faq.txt"),
    )
    for source in sources:
        assert CitationFormat.parse_all(CitationFormat.format(source)) == [source]


def test_format_exact_forms():
    assert CitationFormat.format(make_source("otpuska.pdf", 3)) == "[otpuska.pdf, стр. 3]"
    assert (
        CitationFormat.format(make_source("komandirovki.docx", section="3. Суточные"))
        == '[komandirovki.docx, раздел "3. Суточные"]'
    )
    assert CitationFormat.format(make_source("faq.txt")) == "[faq.txt]"


def test_confirmed_cyrillic_name_and_dedupe():
    answer = (
        "Первое [Положение об отпусках.pdf, стр. 3]. Второе [Положение об отпусках.pdf, стр. 3]. "
        "Третье [Положение об отпусках.pdf, стр.1]."
    )
    found = [make_source("Положение об отпусках.pdf", 1), make_source("Положение об отпусках.pdf", 3)]
    assert verifier.confirmed_sources(answer, found) == [
        make_source("Положение об отпусках.pdf", 3),
        make_source("Положение об отпусках.pdf", 1),
    ]


def test_pattern_ignores_arbitrary_brackets():
    text = "Обычный [просто текст в скобках] и [файл.exe] и [doc.md, что-то ещё]"
    assert CitationFormat.parse_all(text) == []


def test_no_citations_returns_empty():
    answer = "В загруженных документах нет ответа на этот вопрос"
    assert verifier.confirmed_sources(answer, [make_source("a.pdf", 1)]) == []


def test_found_sources_only_current_turn():
    first_source = make_source("a.pdf", 1)
    second_source = make_source("b.md", section="Оборудование")
    messages = [
        HumanMessage("первый"),
        ToolMessage("...", tool_call_id="1", name="search_documents", artifact=[first_source]),
        AIMessage("ответ [a.pdf, стр. 1]"),
        HumanMessage("второй"),
        ToolMessage("...", tool_call_id="2", name="search_documents", artifact=[second_source]),
        ToolMessage("...", tool_call_id="3", name="search_documents", artifact=[second_source, first_source]),
        ToolMessage("- a.pdf (1 фрагм.)", tool_call_id="4", name="list_documents"),
        AIMessage('ответ [b.md, раздел "Оборудование"]'),
    ]
    assert verifier.found_sources(messages) == [second_source, first_source]


def test_found_sources_include_search_of_unfinished_previous_turn():
    first_source = make_source("a.pdf", 1)
    second_source = make_source("b.md", section="Оборудование")
    messages = [
        HumanMessage("первый"),
        ToolMessage("...", tool_call_id="1", name="search_documents", artifact=[first_source]),
        AIMessage("ответ [a.pdf, стр. 1]"),
        HumanMessage("второй"),
        AIMessage("", tool_calls=[{"name": "search_documents", "args": {"query": "q"}, "id": "2"}]),
        ToolMessage("...", tool_call_id="2", name="search_documents", artifact=[second_source]),
        HumanMessage("второй, повтор после ошибки"),
        AIMessage('ответ [b.md, раздел "Оборудование"]'),
    ]
    assert verifier.found_sources(messages) == [second_source]


def test_answer_sources_checks_answer_against_its_turn():
    source = make_source("a.pdf", 1)
    messages = [
        HumanMessage("вопрос"),
        ToolMessage("...", tool_call_id="1", name="search_documents", artifact=[source]),
        AIMessage("ответ [a.pdf, стр. 1] [a.pdf, стр. 7]"),
    ]
    assert verifier.answer_sources(messages, 2) == [source]


def test_confirmed_file_name_with_comma():
    found = [make_source("Положение, ред. 2.pdf", 1)]
    answer = "Ответ [Положение, ред. 2.pdf, стр. 1]"
    assert verifier.confirmed_sources(answer, found) == found
