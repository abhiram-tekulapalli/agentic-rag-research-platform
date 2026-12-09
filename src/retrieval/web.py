"""Bounded web discovery from fixed provider endpoints; no arbitrary URL fetching."""
import html
import re
from urllib.parse import quote, urlsplit

import requests


class ProviderError(RuntimeError):
    pass


def safe_url(value):
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username:
            return value
    except (ValueError, TypeError):
        pass
    return ""


def plain_text(value):
    return html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).strip()


class WebSearch:
    def __init__(self, settings):
        self.settings = settings

    def search(self, query, limit=4):
        try:
            if self.settings.tavily_api_key:
                response = requests.post("https://api.tavily.com/search", json={
                    "api_key": self.settings.tavily_api_key, "query": query,
                    "max_results": limit, "search_depth": "basic",
                    "include_answer": False, "include_raw_content": False,
                }, timeout=(5, 25))
                response.raise_for_status()
                return [{"title": str(r.get("title", "Web source"))[:300],
                         "url": safe_url(r.get("url", "")),
                         "text": plain_text(r.get("content", ""))[:12000],
                         "kind": "web", "metadata": {"provider": "Tavily", "coverage": "search excerpt"}}
                        for r in response.json().get("results", [])[:limit] if r.get("content")]
            response = requests.get("https://en.wikipedia.org/w/api.php", params={
                "action": "query", "format": "json", "generator": "search",
                "gsrsearch": query, "gsrlimit": limit, "prop": "extracts",
                "explaintext": 1, "exintro": 1, "exlimit": "max",
            }, headers={"User-Agent": "ResearchAtlas/0.1 (local research application)"}, timeout=(5, 20))
            response.raise_for_status()
            return [{"title": r["title"],
                     "url": "https://en.wikipedia.org/wiki/" + quote(r["title"].replace(" ", "_")),
                     "text": plain_text(r.get("extract", ""))[:12000], "kind": "web",
                     "metadata": {"provider": "Wikipedia", "coverage": "article introduction"}}
                    for r in (response.json().get("query") or {}).get("pages", {}).values() or ()
                    if r.get("extract")][:limit]
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
            # Provider response bodies and request URLs may contain secrets: never expose them.
            raise ProviderError("Web search is unavailable. Check your connection and provider settings.") from exc
