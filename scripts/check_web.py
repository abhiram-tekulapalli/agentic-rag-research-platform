"""Read-only live check of the no-key web provider."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import Settings
from src.retrieval.web import WebSearch

if __name__ == "__main__":
    records = WebSearch(Settings(data_dir=Path("data/platform"))).search("federated learning", limit=3)
    if not records:
        raise SystemExit("No live web results were returned.")
    for record in records:
        print(record["title"], "|", len(record["text"]), "characters |", record["url"])
