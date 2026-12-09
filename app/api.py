"""Local HTTP API and browser application."""
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.agent import ResearchAgent
from src.config import ROOT, Settings
from src.ingestion.documents import normalize, parse_document
from src.store import Store


class ResearchRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=8, max_length=1200)
    mode: Literal["library", "web", "hybrid"] = "hybrid"
    source_ids: list[str] | None = Field(default=None, max_length=100)
    include_papers: bool = False


class NoteRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=30, max_length=200_000)


def create_app(settings=None, agent_factory=ResearchAgent):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        store = Store(settings.data_dir)
        store.recover_runs()
        app.state.store = store
        app.state.agent = agent_factory(store, settings)
        app.state.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="research")
        app.state.capacity = threading.BoundedSemaphore(4)
        yield
        app.state.pool.shutdown(wait=True, cancel_futures=False)

    app = FastAPI(title="Research Atlas", version="0.1.0", lifespan=lifespan)
    # Single-user service. A public deployment requires authentication and tenant isolation.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"])

    @app.middleware("http")
    async def local_boundaries(request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse({"detail": "Cross-origin changes are not allowed."}, status_code=403)
            if request.headers.get("sec-fetch-site") == "cross-site":
                return JSONResponse({"detail": "Cross-site changes are not allowed."}, status_code=403)
            try:
                if int(request.headers.get("content-length", "0")) > settings.max_upload_bytes + 65536:
                    return JSONResponse({"detail": "Upload exceeds the 10 MB limit."}, status_code=413)
            except ValueError:
                return JSONResponse({"detail": "Invalid content length."}, status_code=400)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/status")
    def status():
        return {"status": "ok", "version": "0.1.0", "llm_enabled": settings.llm_enabled,
                "model": settings.llm_model if settings.llm_enabled else None,
                "web_provider": "Tavily" if settings.tavily_api_key else "Wikipedia",
                "retrieval_mode": settings.retrieval_mode,
                "sources": len(app.state.store.sources()), "max_upload_mb": 10}

    @app.get("/api/documents")
    def documents():
        return app.state.store.sources()

    @app.post("/api/documents", status_code=201)
    def upload(file: UploadFile = File(...)):
        try:
            content = file.file.read(settings.max_upload_bytes + 1)
        finally:
            file.file.close()
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(413, "Upload exceeds the 10 MB limit.")
        filename = Path((file.filename or "document").replace("\\", "/")).name
        try:
            pages = parse_document(filename, content, settings.max_document_chars)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return app.state.store.add_source(filename, pages, metadata={"filename": filename, "pages": len(pages)})

    @app.post("/api/documents/text", status_code=201)
    def add_note(note: NoteRequest):
        text = normalize(note.text)
        if not text:
            raise HTTPException(422, "The document must contain readable text.")
        return app.state.store.add_source(note.title, [(1, text)], kind="note")

    @app.delete("/api/documents/{source_id}")
    def delete_document(source_id: str):
        if not app.state.store.delete_source(source_id):
            raise HTTPException(404, "Source not found.")
        return {"deleted": True}

    @app.post("/api/research", status_code=202)
    def research(request: ResearchRequest):
        if request.source_ids is not None:
            known = {s["id"] for s in app.state.store.sources() if s["kind"] in {"upload", "note"}}
            if set(request.source_ids) - known:
                raise HTTPException(422, "One or more selected documents no longer exist.")
        if not app.state.capacity.acquire(blocking=False):
            raise HTTPException(429, "Four research runs are already accepted (two running, two queued). Wait for one to finish.")
        try:
            run_id = app.state.store.create_run(request.question, request.mode)

            def work():
                try:
                    app.state.agent.run(run_id, request.question, request.mode, request.source_ids, request.include_papers)
                finally:
                    app.state.capacity.release()

            app.state.pool.submit(work)
        except Exception:
            app.state.capacity.release()
            raise
        return {"id": run_id, "status": "queued"}

    @app.get("/api/research")
    def history():
        return app.state.store.runs()

    @app.get("/api/research/{run_id}")
    def get_research(run_id: str):
        run = app.state.store.get_run(run_id)
        if run is None:
            raise HTTPException(404, "Research run not found.")
        return run

    @app.get("/api/research/{run_id}/report")
    def download_report(run_id: str, format: Literal["markdown", "json"] = "markdown"):
        run = get_research(run_id)
        if run["status"] != "completed":
            raise HTTPException(409, "This report is not finished yet.")
        if format == "json":
            return JSONResponse(run, headers={"Content-Disposition": f'attachment; filename="research-{run_id}.json"'})
        return Response(run["report_markdown"], media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="research-{run_id}.md"'})

    app.mount("/static", StaticFiles(directory=ROOT / "app" / "static"), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(ROOT / "app" / "static" / "index.html")

    return app


app = create_app()
