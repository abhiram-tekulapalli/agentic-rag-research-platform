"""Bounded plan -> search -> retrieve -> assess -> synthesize -> verify workflow."""
import logging
import re
from collections import Counter
from itertools import zip_longest

import requests

from src.llm import LanguageModel
from src.retrieval.local import Retriever
from src.retrieval.semantic_scholar import search_papers
from src.retrieval.web import ProviderError, WebSearch, safe_url
from src.store import now, terms

logger = logging.getLogger(__name__)


def evidence_findings(evidence, question):
    keywords = set(terms(question))
    findings = []
    for item in evidence:
        sentences = re.split(r"(?<=[.!?])\s+|\n+", item["text"])
        candidates = [s.strip() for s in sentences if len(s.strip()) >= 30]
        if not candidates:
            candidates = [item["text"]]
        best = max(candidates, key=lambda s: len(keywords.intersection(terms(s))))[:600]
        if not best.strip():
            continue
        findings.append({"claim": best, "quote": best, "citation_id": item["citation_id"]})
    return findings


def verified_findings(result, evidence):
    """Reject invented citation IDs or quotations, without claiming semantic verification."""
    lookup = {item["citation_id"]: item["text"] for item in evidence}
    accepted = []
    if not isinstance(result.get("findings"), list):
        return []
    for finding in result["findings"][:8]:
        if not isinstance(finding, dict):
            continue
        citation, quote, claim = (finding.get(key) for key in ("citation_id", "quote", "claim"))
        if not all(isinstance(value, str) for value in (citation, quote, claim)):
            continue
        if citation in lookup and 30 <= len(quote) <= 600 and quote in lookup[citation] and claim.strip():
            accepted.append({"claim": claim[:1600], "quote": quote, "citation_id": citation})
    return accepted


def markdown_text(value):
    # Exports contain source-controlled text as literal text, not active Markdown/HTML.
    return re.sub(r"([\\`*_{}\[\]()<>#!|])", r"\\\1", str(value)).replace("\n", " ")


def build_report(question, payload):
    lines = ["# Research report", "", markdown_text(question), "",
             f"Generated: {now()}", f"Mode: {payload['generation_mode']}", "", "## Findings", ""]
    if not payload["findings"]:
        lines.append("Insufficient evidence to answer this question from the searched sources.")
    for finding in payload["findings"]:
        lines.extend([f"- {markdown_text(finding['claim'])} [{finding['citation_id']}]", ""])
    lines.extend(["## Evidence and sources", ""])
    for item in payload["evidence"]:
        lines.extend([f"### [{item['citation_id']}] {markdown_text(item['title'])}",
                      f"Location: {('page ' + str(item['page'])) if item['kind'] == 'upload' else markdown_text(item['kind'])}",
                      "URL: " + markdown_text(item["url"]) if item["url"] else "Source: local document",
                      "", "> " + markdown_text(item["text"]), ""])
    lines.extend(["## Limitations and open questions", ""])
    lines.extend("- " + markdown_text(gap) for gap in payload["gaps"] + payload["warnings"])
    lines.extend(["", "## Research queries", ""])
    lines.extend("- " + markdown_text(query) for query in payload["queries"])
    return "\n".join(lines) + "\n"


class ResearchAgent:
    def __init__(self, store, settings, web=None, llm=None):
        self.store, self.settings = store, settings
        self.web = web or WebSearch(settings)
        self.llm = llm or LanguageModel(settings)
        self.retriever = Retriever(store, settings)

    def run(self, run_id, question, mode, source_ids=None, include_papers=False):
        payload = {"events": [], "warnings": [], "queries": [], "evidence": [], "findings": [],
                   "gaps": [], "generation_mode": "evidence", "source_ids": source_ids,
                   "include_papers": include_papers}

        def event(stage, message):
            payload["events"].append({"stage": stage, "message": message, "at": now()})
            self.store.update_run(run_id, "running", payload)

        def gather(query):
            event("search", "Searching the web: " + query)
            try:
                records = self.web.search(query, limit=4)
            except ProviderError as exc:
                payload["warnings"].append(str(exc))
                return
            for record in records:
                if not record.get("text", "").strip():
                    continue
                imported = self.store.add_source(
                    record["title"], [(1, record["text"])], record["kind"],
                    safe_url(record["url"]), record.get("metadata"),
                )
                web_ids.add(imported["id"])

        def retrieve():
            groups = []
            for query in [question] + payload["queries"]:
                if mode in {"library", "hybrid"}:
                    groups.append(self.retriever.search(query, source_ids=source_ids, uploads_only=True))
                if mode in {"web", "hybrid"}:
                    groups.append(self.retriever.search(query, source_ids=sorted(web_ids)))
            seen, counts, selected = set(), Counter(), []
            rows = (row for batch in zip_longest(*groups) for row in batch if row is not None)
            # Round-robin queries and source pools so library results cannot crowd out the web.
            for row in rows:
                if row["chunk_id"] in seen or counts[row["source_id"]] >= 2:
                    continue
                # Expansion queries must not introduce passages about only a generic word
                # from the original question (e.g. 'learning' without 'federated').
                keywords = terms(question)
                searchable = (row["title"] + " " + row["text"]).lower()
                matches = sum(word in searchable for word in keywords)
                if self.settings.retrieval_mode == "lexical" and matches < min(2, len(keywords)):
                    continue
                seen.add(row["chunk_id"])
                counts[row["source_id"]] += 1
                selected.append({**row, "citation_id": "S" + str(len(selected) + 1)})
                if len(selected) == 8:
                    break
            return selected

        try:
            event("plan", "Building a bounded research plan.")
            compact = " ".join(terms(question))[:200] or question[:200]
            queries = [compact]
            if self.llm.enabled:
                try:
                    queries = self.llm.plan(question) or queries
                except ProviderError as exc:
                    payload["warnings"].append(str(exc) + " Using keyword planning.")
            payload["queries"] = list(dict.fromkeys(queries))[:2]
            web_ids = set()
            if mode in {"web", "hybrid"}:
                if not self.settings.tavily_api_key:
                    payload["warnings"].append("Web discovery is limited to Wikipedia introductions. Configure Tavily for broader web coverage.")
                for query in payload["queries"]:
                    gather(query)
                if include_papers:
                    event("papers", "Searching Semantic Scholar for paper abstracts.")
                    try:
                        papers = search_papers(payload["queries"][0], limit=5, api_key=self.settings.semantic_scholar_api_key)
                        for paper in papers:
                            if paper.get("abstract"):
                                imported = self.store.add_source(
                                    paper["title"], [(1, paper["abstract"])], "paper",
                                    safe_url(paper.get("url", "")),
                                    {"year": paper.get("year"), "coverage": "abstract", "provider": "Semantic Scholar"},
                                )
                                web_ids.add(imported["id"])
                    except (requests.RequestException, ValueError, RuntimeError, KeyError, TypeError):
                        payload["warnings"].append("Scholarly search is unavailable. Other sources were still searched.")
            event("retrieve", "Ranking passages and selecting up to eight excerpts.")
            evidence = retrieve()
            event("assess", f"Found {len(evidence)} passages from {len({e['source_id'] for e in evidence})} sources.")
            if len({e["source_id"] for e in evidence}) < 3 and mode != "library":
                followup = (compact + " research evidence limitations")[:230]
                if followup not in payload["queries"]:
                    payload["queries"].append(followup)
                    gather(followup)
                    evidence = retrieve()
            payload["evidence"] = evidence
            event("synthesize", "Preparing findings linked to source excerpts.")
            if evidence and self.llm.enabled:
                try:
                    result = self.llm.synthesize(question, evidence)
                    findings = verified_findings(result, evidence)
                    raw = result.get("findings", [])
                    rejected = len(raw) - len(findings) if isinstance(raw, list) else 0
                    if findings:
                        payload["findings"] = findings
                        payload["generation_mode"] = "synthesis"
                        gaps = result.get("gaps", [])
                        if isinstance(gaps, list):
                            payload["gaps"] = [g[:500] for g in gaps[:4] if isinstance(g, str)]
                        if rejected > 0:
                            payload["warnings"].append(
                                f"Dropped {rejected} generated finding(s) that failed citation checks; "
                                "keeping the remaining verified findings.")
                    else:
                        payload["warnings"].append("Generated findings failed citation checks. Showing source excerpts instead.")
                except ProviderError as exc:
                    payload["warnings"].append(str(exc) + " Showing source excerpts instead.")
            if not payload["findings"]:
                payload["findings"] = evidence_findings(evidence, question)
            if not evidence:
                payload["gaps"].append("No relevant passages were found. Add sources or make the question more specific.")
            elif len({e["source_id"] for e in evidence}) < 3:
                payload["gaps"].append("Fewer than three independent sources were retrieved; findings need broader corroboration.")
            if payload["generation_mode"] == "evidence":
                payload["gaps"].append("This report contains retrieved excerpts, not an AI-written answer. Excerpts may only address part of the question.")
            payload["gaps"].append("Citation IDs and quoted text are checked; this does not prove a claim is true or supported by the wider literature.")
            payload["warnings"] = list(dict.fromkeys(payload["warnings"]))
            event("verify", "Checked source references and preserved the supporting excerpts.")
            payload["report_markdown"] = build_report(question, payload)
            payload["events"].append({"stage": "complete", "message": "Report saved to your research history.", "at": now()})
            self.store.update_run(run_id, "completed", payload)
        except Exception as exc:
            logger.error("Research run %s failed (%s).", run_id, type(exc).__name__)
            payload["error"] = "Research could not finish. Check retrieval configuration and server setup, then retry."
            self.store.update_run(run_id, "failed", payload)
