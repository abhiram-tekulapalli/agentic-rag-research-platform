import io
import time
import threading
from dataclasses import replace
from unittest.mock import Mock

import pytest
import requests
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.api import create_app
from src.agent import ResearchAgent, verified_findings
from src.config import Settings
from src.ingestion.documents import chunk_pages, parse_document
from src.llm import LanguageModel
from src.retrieval.semantic_scholar import search_papers
from src.retrieval.web import ProviderError, WebSearch, safe_url
from src.store import Store

TEXT = ("Federated learning keeps training data on client devices. "
        "Model updates can still expose private information. "
        "Differential privacy adds noise to reduce information leakage. "
        "Secure aggregation hides individual client updates from the server.")


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path)


@pytest.fixture
def store(settings):
    return Store(settings.data_dir)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as client:
        yield client


def wait_run(client, run_id):
    for _ in range(100):
        run = client.get(f"/api/research/{run_id}").json()
        if run["status"] not in {"queued", "running"}:
            return run
        time.sleep(0.02)
    pytest.fail("Research did not finish")


def test_upload_research_citations_export_delete_and_persistence(client, settings):
    upload = client.post("/api/documents", files={"file": ("privacy.txt", TEXT.encode())})
    assert upload.status_code == 201
    source_id = upload.json()["id"]
    duplicate = client.post("/api/documents", files={"file": ("renamed.txt", TEXT.encode())})
    assert duplicate.json()["duplicate"]
    run_id = client.post("/api/research", json={"question": "How does federated learning protect privacy?", "mode": "library"}).json()["id"]
    run = wait_run(client, run_id)
    assert run["status"] == "completed"
    assert run["generation_mode"] == "evidence"
    assert run["findings"] and run["evidence"][0]["source_id"] == source_id
    for finding in run["findings"]:
        excerpt = next(e for e in run["evidence"] if e["citation_id"] == finding["citation_id"])
        assert finding["quote"] in excerpt["text"]
    report = client.get(f"/api/research/{run_id}/report")
    assert report.status_code == 200 and "[S1]" in report.text
    assert "attachment" in report.headers["content-disposition"]
    assert client.get(f"/api/research/{run_id}/report?format=json").json()["id"] == run_id
    assert Store(settings.data_dir).get_run(run_id)["status"] == "completed"
    assert client.delete(f"/api/documents/{source_id}").status_code == 200
    assert client.get("/api/documents").json() == []
    assert client.get(f"/api/research/{run_id}").json()["evidence"]
    assert Store(settings.data_dir).search("federated") == []


@pytest.mark.parametrize("name,content,expected", [
    ("empty.txt", b"   ", "No readable"),
    ("bad.txt", b"\xff\xfe", "UTF-8"),
    ("bad.exe", b"program", "Supported file types"),
    ("broken.pdf", b"not a pdf", "Unable to read"),
])
def test_invalid_uploads(client, name, content, expected):
    response = client.post("/api/documents", files={"file": (name, content)})
    assert response.status_code == 422
    assert expected in response.json()["detail"]


def test_pasted_note_is_added_and_rejects_empty_text(client):
    created = client.post("/api/documents/text", json={"title": "Notes", "text": TEXT})
    assert created.status_code == 201
    kind = next(s for s in client.get("/api/documents").json() if s["id"] == created.json()["id"])
    assert kind["kind"] == "note"
    assert kind["title"] == "Notes"
    assert client.post("/api/documents/text", json={"title": "Empty", "text": "   "}).status_code == 422


def test_retrieval_mode_and_limits_are_validated(monkeypatch, tmp_path):
    monkeypatch.setenv("RETRIEVAL_MODE", "hybrid ")
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "2048")
    monkeypatch.setenv("MAX_DOCUMENT_CHARS", "500")
    built = Settings.from_env()
    assert built.retrieval_mode == "hybrid"
    assert (built.max_upload_bytes, built.max_document_chars) == (2048, 500)
    monkeypatch.setenv("RETRIEVAL_MODE", "semantic")
    with pytest.raises(ValueError, match="RETRIEVAL_MODE"):
        Settings.from_env()
    monkeypatch.setenv("RETRIEVAL_MODE", "lexical")
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "-1")
    with pytest.raises(ValueError, match="MAX_UPLOAD_BYTES"):
        Settings.from_env()


def test_upload_limits(settings):
    with TestClient(create_app(replace(settings, max_upload_bytes=20))) as client:
        assert client.post("/api/documents", files={"file": ("large.txt", b"x" * 21)}).status_code == 413
    with pytest.raises(ValueError, match="character limit"):
        parse_document("file.txt", b"x" * 100, max_chars=50)


def make_pdf(text=None, encrypted=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    if text:
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("password")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def test_pdf_text_and_page_provenance(client):
    response = client.post("/api/documents", files={"file": ("paper.pdf", make_pdf("Federated learning protects local data."))})
    assert response.status_code == 201
    result = client.post("/api/research", json={"question": "What is federated learning?", "mode": "library"})
    run = wait_run(client, result.json()["id"])
    assert run["evidence"][0]["page"] == 1
    assert run["evidence"][0]["title"] == "paper.pdf"


def test_scanned_and_encrypted_pdf():
    with pytest.raises(ValueError, match="OCR"):
        parse_document("scan.pdf", make_pdf())
    with pytest.raises(ValueError, match="Password"):
        parse_document("locked.pdf", make_pdf(encrypted=True))


def test_chunking_covers_pages_without_losing_content():
    pages = [(1, " ".join(f"word{i}" for i in range(700))), (3, "Second page content.")]
    chunks = chunk_pages(pages)
    assert chunks[-1]["page"] == 3
    assert all(len(c["text"]) <= 1200 for c in chunks)
    for word in pages[0][1].split():
        assert any(word in c["text"] for c in chunks)
    assert chunks[1]["text"][:100] in chunks[0]["text"]


def test_empty_library_abstains(client):
    run_id = client.post("/api/research", json={"question": "Does quantum computing cure insomnia?", "mode": "library"}).json()["id"]
    run = wait_run(client, run_id)
    assert run["status"] == "completed" and not run["findings"]
    assert "Insufficient evidence" in run["report_markdown"]


def test_input_validation_and_local_request_boundaries(client):
    for body in ({"question": "        "}, {"question": "Valid question", "mode": "invalid"}, {"question": "Valid question", "source_ids": ["missing"]}):
        assert client.post("/api/research", json=body).status_code == 422
    assert client.get("/api/research/missing").status_code == 404
    assert client.delete("/api/documents/missing").status_code == 404
    assert client.post("/api/research", json={"question": "A valid question"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    home = client.get("/")
    assert home.status_code == 200 and "Follow the evidence" in home.text
    assert "frame-ancestors 'none'" in home.headers["content-security-policy"]
    assert client.get("/static/app.js").status_code == 200
    assert not any("key" in k for k in client.get("/api/status").json())


def test_search_scope_stemming_and_punctuation(store):
    first = store.add_source("Client privacy", [(1, TEXT)])
    second = store.add_source("Private web note", [(1, "Federated learning aggregates gradients.")], kind="web")
    assert store.search('learning? OR "privacy"; DROP TABLE sources;')
    assert all(r["source_id"] == first["id"] for r in store.search("learn", uploads_only=True))
    assert all(r["source_id"] == second["id"] for r in store.search("federated", source_ids=[second["id"]]))
    assert not store.search("federated", source_ids=[])


def test_recover_only_unfinished_runs(store):
    unfinished = store.create_run("unfinished question", "library")
    complete = store.create_run("completed question", "library")
    store.update_run(complete, "completed", {"findings": []})
    store.recover_runs()
    assert store.get_run(unfinished)["status"] == "failed"
    assert store.get_run(complete)["status"] == "completed"


def test_unknown_citations_and_fabricated_quotes_rejected():
    evidence = [{"citation_id": "S1", "text": TEXT}]
    good = {"claim": "Training data remains local.", "citation_id": "S1", "quote": TEXT[:55]}
    bad_id = {**good, "citation_id": "S999"}
    bad_quote = {**good, "quote": "This source proves that privacy is always guaranteed."}
    assert verified_findings({"findings": [bad_id, bad_quote, good]}, evidence) == [good]


def test_hybrid_research_uses_local_and_web_evidence(store, settings):
    local = store.add_source("Local privacy", [(1, TEXT)])
    web = Mock()
    web.search.return_value = [{"title": "Web privacy", "text": "Federated learning can leak private information through gradients.", "url": "https://example.org/research", "kind": "web", "metadata": {}}]
    agent = ResearchAgent(store, settings, web=web)
    run_id = store.create_run("federated privacy", "hybrid")
    agent.run(run_id, "federated privacy", "hybrid")
    run = store.get_run(run_id)
    assert run["status"] == "completed"
    assert {e["kind"] for e in run["evidence"]} == {"upload", "web"}
    assert local["id"] in {e["source_id"] for e in run["evidence"]}
    assert web.search.call_count == 2  # Adaptive follow-up on limited source diversity.


def test_provider_failure_still_produces_local_report(store, settings):
    store.add_source("Local", [(1, TEXT)])
    web = Mock()
    web.search.side_effect = ProviderError("Web search unavailable.")
    agent = ResearchAgent(store, settings, web=web)
    run_id = store.create_run("federated privacy", "hybrid")
    agent.run(run_id, "federated privacy", "hybrid")
    run = store.get_run(run_id)
    assert run["status"] == "completed" and run["findings"]
    assert any("unavailable" in warning for warning in run["warnings"])


@pytest.mark.parametrize("invalid", [False, True])
def test_llm_synthesis_and_invalid_response_fallback(store, settings, invalid):
    store.add_source("Local", [(1, TEXT)])
    llm = Mock(enabled=True)
    llm.plan.return_value = ["federated privacy"]
    llm.synthesize.return_value = {"findings": [{"claim": "Training data remains local.", "quote": TEXT[:55], "citation_id": "S999" if invalid else "S1"}], "gaps": ["Long-term evidence is missing."]}
    agent = ResearchAgent(store, settings, llm=llm)
    run_id = store.create_run("federated privacy", "library")
    agent.run(run_id, "federated privacy", "library")
    run = store.get_run(run_id)
    assert run["status"] == "completed"
    assert run["generation_mode"] == ("evidence" if invalid else "synthesis")


def test_web_response_parsing_and_unsafe_link_rejection(settings, monkeypatch):
    response = Mock()
    response.json.return_value = {"query": {"pages": {"1": {"title": "Federated learning", "extract": "Federated learning &amp; privacy"}}}}
    monkeypatch.setattr(requests, "get", Mock(return_value=response))
    rows = WebSearch(settings).search("federated learning")
    assert rows[0]["text"] == "Federated learning & privacy"
    assert rows[0]["url"].startswith("https://en.wikipedia.org/wiki/")
    assert safe_url("javascript:alert(1)") == ""
    assert safe_url("https://user:password@example.org") == ""


def test_scholar_retries_are_bounded(monkeypatch):
    limited = Mock(status_code=429, headers={"Retry-After": "999999"})
    limited.raise_for_status.side_effect = requests.HTTPError("rate limited")
    get = Mock(return_value=limited)
    sleep = Mock()
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr("src.retrieval.semantic_scholar.time.sleep", sleep)
    with pytest.raises(requests.HTTPError):
        search_papers("federated", api_key="", limit=5)
    assert get.call_count == 3
    assert [c.args[0] for c in sleep.call_args_list] == [5, 5]


def test_llm_errors_do_not_expose_secrets(settings, monkeypatch):
    monkeypatch.setattr(requests, "post", Mock(side_effect=requests.ConnectionError("secret-key-value")))
    llm = LanguageModel(replace(settings, llm_api_key="secret-key-value", llm_model="test"))
    with pytest.raises(ProviderError) as exc:
        llm.plan("research question")
    assert "secret-key-value" not in str(exc.value)


def test_hybrid_does_not_crowd_out_web_sources(store, settings):
    for i in range(8):
        store.add_source(f"Local {i}", [(1, TEXT + f" Study {i}.")])
    web = Mock()
    web.search.return_value = [{"title": "External evidence", "text": "Federated learning can leak private information through gradients.", "url": "https://example.org/study", "kind": "web", "metadata": {}}]
    agent = ResearchAgent(store, settings, web=web)
    run_id = store.create_run("federated learning privacy", "hybrid")
    agent.run(run_id, "federated learning privacy", "hybrid")
    run = store.get_run(run_id)
    assert len(run["evidence"]) == 8
    assert {e["kind"] for e in run["evidence"]} == {"upload", "web"}


def test_job_capacity_and_incomplete_export(settings):
    release = threading.Event()

    class BlockingAgent:
        def __init__(self, store, settings):
            self.store = store

        def run(self, run_id, *args):
            release.wait(10)
            self.store.update_run(run_id, "completed", {"events": []})

    with TestClient(create_app(settings, agent_factory=BlockingAgent)) as client:
        try:
            results = [client.post("/api/research", json={"question": "A research question", "mode": "library"}) for _ in range(4)]
            assert all(result.status_code == 202 for result in results)
            assert client.post("/api/research", json={"question": "A fifth research question"}).status_code == 429
            run_id = results[0].json()["id"]
            assert client.get(f"/api/research/{run_id}/report").status_code == 409
        finally:
            release.set()


def test_pdf_page_locations_affect_deduplication(store):
    first = store.add_source("first.pdf", [(1, TEXT)])
    second = store.add_source("second.pdf", [(2, TEXT)])
    assert first["id"] != second["id"]


def test_tavily_request_and_excerpt_provenance(settings, monkeypatch):
    response = Mock()
    response.json.return_value = {"results": [{"title": "Study", "content": "Federated privacy research excerpt.", "url": "https://example.org/study"}]}
    post = Mock(return_value=response)
    monkeypatch.setattr(requests, "post", post)
    results = WebSearch(replace(settings, tavily_api_key="test-key")).search("federated privacy")
    assert results[0]["metadata"]["coverage"] == "search excerpt"
    assert post.call_args.kwargs["json"]["api_key"] == "test-key"
    assert "test-key" not in str(results)


def test_generic_keyword_match_is_not_treated_as_specific_evidence(store, settings):
    store.add_source("General introduction", [(1, "Machine learning learns statistical patterns from data.")])
    relevant = store.add_source("Federated research", [(1, TEXT)])
    agent = ResearchAgent(store, settings)
    run_id = store.create_run("What is federated learning?", "library")
    agent.run(run_id, "What is federated learning?", "library")
    assert {e["source_id"] for e in store.get_run(run_id)["evidence"]} == {relevant["id"]}
