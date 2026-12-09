# Project summary

## Purpose

Research Atlas is an agentic retrieval-augmented research platform. It helps a researcher move from a question to an inspectable evidence report using uploaded documents and online sources. Its central unit is a research run containing the question, plan, activity log, source snapshots, findings, citations, limitations, and exportable report.

## Starting point

The repository began as a Python experiment: a Semantic Scholar API client, scripts demonstrating sentence embeddings and Chroma, a small existing Chroma data directory, and a command-line paper-search example. The README was empty; the application, test and documentation folders had no implementation. The entry point expected a dictionary although the updated search function returned a list. The old virtual environment depended on a missing Windows Python 3.11 installation.

## What is implemented now

1. **Research workspace:** a responsive browser UI with research questions, source scopes, paper-search option, document selection, live progress, and separate findings/evidence/activity views.
2. **Document ingestion:** PDF, text and Markdown uploads plus pasted text; readable-text validation, size bounds, duplicate detection, chunk overlap, and page provenance.
3. **Evidence storage:** SQLite sources and chunks, a full-text retrieval index, and durable snapshots of completed reports.
4. **Online discovery:** Wikipedia introduction search without keys, Tavily general web search when configured, and optional Semantic Scholar paper abstracts.
5. **Retrieval:** working BM25 lexical retrieval, source filtering, duplicate removal, source diversity, and optional Sentence Transformer hybrid retrieval.
6. **Research agent:** bounded planning, tool execution, coverage assessment, one adaptive follow-up, synthesis, reference checks, and report persistence.
7. **Answer modes:** exact source excerpts without a model; model-written findings with grounded quotes when a compatible model is configured and passes checks.
8. **Provenance:** every finding references a source excerpt. PDF evidence includes a page number. Reports retain their evidence after the corresponding library source is removed.
9. **Persistence and export:** research history, Markdown and JSON downloads, and explicit interrupted-run handling after restart.
10. **Engineering foundation:** validated FastAPI routes, bounded job capacity, request origin/host restrictions, server-side secrets, escaped UI rendering, tests, dependency files, setup documentation, and CI configuration.

## How RAG works here

Retrieval first selects passages relevant to a question. Those passages become the only evidence available to the synthesis step. A language model can then produce findings constrained to that evidence. The platform stores both the findings and the supporting text so the researcher can inspect where an answer came from.

The default retrieval method is lexical, which works without downloading a model. Hybrid retrieval is an optional extension: embeddings find semantically related passages, and rank fusion combines those results with lexical matches. The original Chroma and embedding experiment scripts were removed in favour of the in-process store; they remain in git history and are not the application's live storage layer.

## What makes the workflow agentic

The controller manages a sequence of tool-backed research steps rather than making one model call. It makes a limited decision about whether to search again based on retrieved source diversity. An optional model plans query wording; the controller owns tool access, query limits, retrieval scope and report persistence. It is a bounded research workflow, not a general-purpose autonomous browser or unrestricted tool-calling agent.

## Evidence quality

The platform checks that a generated finding references a known citation ID and includes an exact quote present in its source excerpt. Findings that fail these checks are dropped individually and counted in a warning; if none survive, the report falls back to retrieved excerpts. It also makes evidence gaps and provider failures visible.

These checks prevent fabricated source references and fabricated quotations within accepted findings. They do not verify entailment, source independence, methodological rigor, recency, or scientific truth. The current 'three sources' coverage check counts distinct sources among the retrieved evidence; two different pages may still repeat the same underlying study.

## Configuration still needed for full capabilities

- Set a model endpoint, model ID and API key to enable model-written synthesis and query planning. No model credential was added during implementation.
- Set a Tavily key for general web coverage. The default live web source is Wikipedia, with its narrower scope explicitly shown.
- Optional authenticated Semantic Scholar requests can use the existing private configuration. Credentials are neither printed nor committed.
- Install optional semantic dependencies to use embedding retrieval. This path still needs a real-model smoke test and performance evaluation for the intended library size.

## Remaining development, in priority order

1. **Measure research quality:** build a representative labelled corpus, measure retrieval recall and citation entailment, assess abstention, and track latency/cost for actual research tasks.
2. **Improve research depth:** full-paper parsing, structured literature comparisons, research-date filters, richer metadata, contradiction detection and better follow-up queries.
3. **Improve ingestion:** OCR, table extraction, DOCX, per-document processing jobs, and source versioning.
4. **Production operations:** authentication, tenant isolation, migrations, durable queue workers with cancellation/resume, request quotas, metrics, secret management, backups, and deployment hardening.
5. **Advanced collaboration:** research projects, shared libraries, threaded follow-up questions, editable reports, bibliography formats and review workflows.

## Honest completion status

The core single-user workflow is implemented and verified with automated tests and a browser check. Live Wikipedia discovery works. A configured commercial/local language model, Tavily, and the optional embedding model have not been exercised live. The project is now a usable development foundation with a clear architecture; 'perfect' would require the quality evaluation and production work listed above.
