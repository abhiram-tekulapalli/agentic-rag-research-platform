"""Environment configuration, resolved relative to the project root."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

RETRIEVAL_MODES = ("lexical", "hybrid")


def _positive_int(name, default):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    llm_base_url: str = "https://ai-gateway.vercel.sh/v1"
    llm_api_key: str = ""
    llm_model: str = ""
    tavily_api_key: str = ""
    semantic_scholar_api_key: str = ""
    retrieval_mode: str = "lexical"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    max_upload_bytes: int = 10 * 1024 * 1024
    max_document_chars: int = 200_000

    @property
    def llm_enabled(self):
        return bool(self.llm_api_key and self.llm_model)

    @classmethod
    def from_env(cls):
        directory = Path(os.getenv("DATA_DIR", "data/platform"))
        mode = os.getenv("RETRIEVAL_MODE", "lexical").strip().lower()
        if mode not in RETRIEVAL_MODES:
            raise ValueError(f"RETRIEVAL_MODE must be one of {RETRIEVAL_MODES}, got {mode!r}")
        return cls(
            data_dir=directory if directory.is_absolute() else ROOT / directory,
            llm_base_url=os.getenv("LLM_BASE_URL", cls.llm_base_url).rstrip("/"),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_model=os.getenv("LLM_MODEL", ""),
            tavily_api_key=os.getenv("TAVILY_API_KEY", ""),
            semantic_scholar_api_key=os.getenv("SEMANTIC_SCHOLAR_API_KEY", ""),
            retrieval_mode=mode,
            embedding_model=os.getenv("EMBEDDING_MODEL", cls.embedding_model),
            max_upload_bytes=_positive_int("MAX_UPLOAD_BYTES", cls.max_upload_bytes),
            max_document_chars=_positive_int("MAX_DOCUMENT_CHARS", cls.max_document_chars),
        )
