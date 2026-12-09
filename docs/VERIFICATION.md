# Verification notes

Verified on Windows, 14 November 2026, using the dedicated `.venv-platform` Python 3.14 environment.

## User story

Add a document in the browser, ask a research question, follow progress, open its citation, and retain/export the report through the API.

## Evidence collected

Final automated result: **28 collected test cases passed** (23 test functions, 5 parametrised variants). Python lint, JavaScript syntax validation, and `git diff --check` passed. The installed Starlette test helper emits a dependency deprecation warning about future HTTPX support; it did not affect any assertion.

| Boundary | Result |
| --- | --- |
| Server startup | Uvicorn successfully serves the app on localhost:8000 |
| UI to API | Browser pasted-text source appears in Source library |
| API to storage | Integration tests cover uploads, content deduplication and SQLite persistence |
| Storage to retrieval | BM25 returns the expected source; source scope and Porter stemming are tested |
| Research to report | Browser run finishes with an evidence report and a citation button |
| Citation to source | Browser citation opens the exact stored demo source text |
| Report persistence/export | Tests verify Markdown, JSON, fresh-store reads, and snapshots after source removal |
| Live web discovery | Public Wikipedia query returns Federated learning, Federated Learning of Cohorts, and Owkin excerpts |
| Live combined research | A browser run combines the demo local source with Wikipedia evidence; browser console has no warnings or errors |
| Failure handling | Tests cover empty/invalid/oversized files, encrypted/scanned PDFs, empty evidence, provider failures, invented IDs/quotes and restart recovery |
| Static validation | Python lint and JavaScript syntax checks pass |

The browser demo source used during verification was pasted text labelled as demonstration notes, not a research publication. It was never committed: `data/` is git-ignored, so a fresh clone starts with an empty library.

## Not verified live

- A paid or local model's generation quality and compatibility.
- Tavily with an account key or authenticated Semantic Scholar responses.
- Sentence Transformer model download, dense-vector retrieval and memory use.
- Public deployment, concurrent-user isolation, or large-corpus performance.

Automated provider tests use mocked responses. Live Wikipedia testing required network access outside the command sandbox. Pytest needed access to its Windows temporary test directory; the suite passed once that permission was supplied. Third-party test-library deprecation warnings do not affect the passing assertions.
