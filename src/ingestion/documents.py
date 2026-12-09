"""Bounded document parsing and page-preserving text chunking."""
import hashlib
import io
import re
from pathlib import Path


def normalize(text):
    return re.sub(r"[ \t]+", " ", text.replace("\x00", "")).strip()


def parse_document(filename, content, max_chars=200_000):
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md"}:
        try:
            pages = [(1, normalize(content.decode("utf-8-sig")))]
        except UnicodeDecodeError as exc:
            raise ValueError("Text documents must use UTF-8 encoding.") from exc
    elif suffix == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(io.BytesIO(content))
            if reader.is_encrypted:
                raise ValueError("Password-protected PDFs are not supported.")
            if len(reader.pages) > 300:
                raise ValueError("Please upload a PDF with at most 300 pages.")
            pages, total = [], 0
            for index, page in enumerate(reader.pages):
                text = normalize(page.extract_text() or "")
                total += len(text)
                if total > max_chars:
                    raise ValueError(f"Document exceeds the {max_chars:,} character limit.")
                if text:
                    pages.append((index + 1, text))
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Unable to read this PDF. Try exporting it as a text PDF.") from exc
    else:
        raise ValueError("Supported file types: PDF, TXT and Markdown (.md).")
    total = sum(len(text) for _, text in pages)
    if not total:
        raise ValueError("No readable text found. Scanned PDFs need OCR before uploading.")
    if total > max_chars:
        raise ValueError(f"Document exceeds the {max_chars:,} character limit.")
    return pages


def chunk_pages(pages, size=1200, overlap=180):
    if not 0 <= overlap < size:
        raise ValueError("Chunk overlap must be smaller than chunk size.")
    chunks = []
    for page, text in pages:
        start = 0
        while start < len(text):
            end = min(start + size, len(text))
            if end < len(text):
                boundary = text.rfind(" ", start + size // 2, end)
                if boundary > start:
                    end = boundary
            snippet = text[start:end].strip()
            if snippet:
                chunks.append({"page": page, "text": snippet, "ordinal": len(chunks)})
            if end == len(text):
                break
            start = max(start + 1, end - overlap)
    return chunks


def fingerprint(pages, kind, url=""):
    value = kind + "\n" + url + "\n" + "\n".join(f"{page}:{text}" for page, text in pages)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
