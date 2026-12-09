"""Semantic Scholar paper search with bounded retries and a stable list response."""
import os
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

API_URL = "https://api.semanticscholar.org/graph/v1/paper/search"


def search_papers(query, limit=10, *, api_key=None):
    if not query.strip() or not 1 <= limit <= 100:
        raise ValueError("Provide a query and a limit between 1 and 100.")
    api_key = os.getenv("SEMANTIC_SCHOLAR_API_KEY") if api_key is None else api_key
    headers = {"x-api-key": api_key} if api_key else {}

    params = {
        "query": query,
        "fields": "paperId,title,abstract,year,url,authors",
        "limit": limit
    }

    for attempt in range(3):
        response = requests.get(
            API_URL,
            params=params,
            headers=headers,
            timeout=(5, 15)
        )

        if response.status_code == 200:
            return response.json().get("data") or []

        if response.status_code in (429, 500, 502, 503, 504) and attempt < 2:
            retry_after = response.headers.get("Retry-After")

            try:
                wait_time = min(5, max(0, float(retry_after)))
            except (TypeError, ValueError):
                wait_time = 2 ** attempt
            time.sleep(wait_time)
            continue

        response.raise_for_status()

    raise RuntimeError("Semantic Scholar remained unavailable after multiple retries.")
