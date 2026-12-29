"""Phase 3 FastAPI server with Server-Sent Events streaming and Human Review queue API."""

from __future__ import annotations

import io
import json
from collections.abc import AsyncIterator
from typing import Literal

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pypdf import PdfReader

from backend.config import get_settings
from backend.gemini_client import GeminiConfigError
from backend.pipeline import run_pipeline_stream
from backend.schemas import DocumentInput, VerdictLabel
from backend.store import create_store

_MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB per uploaded document
_MAX_UPLOAD_FILES = 5
_ALLOWED_EXTENSIONS = {".txt", ".md", ".pdf"}
_DIST_DIR = (Path(__file__).resolve().parent.parent / "frontend" / "dist").resolve()

app = FastAPI(title="PS01 Hallucination Detection & Fact Verification Agent", version="0.4.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://frontend-raw-co.vercel.app",
        "https://frontend-m2rwx53lc-raw-co.vercel.app",
        "https://frontend-gamma-lemon-60.vercel.app",
        "https://ai-fact-verifier-agent-three.vercel.app",
        "http://localhost:5173",
    ],
    # Or use allow_origins=["*"] while testing for the hackathon
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ReviewActionRequest(BaseModel):
    action: Literal["accept", "override"]
    reviewer_verdict: VerdictLabel | None = None
    note: str = Field(default="", max_length=500)


def _get_store():
    return create_store(get_settings())


def _format_sse(event: str, data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def _extract_upload_text(filename: str, raw_bytes: bytes) -> str:
    lower = filename.lower()
    if lower.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw_bytes))
        return "\n".join((page.extract_text() or "") for page in reader.pages).strip()
    return raw_bytes.decode("utf-8", errors="replace").strip()


@app.get("/api/health")
def health() -> dict:
    """Return service status and model config (never exposes secret key values)."""
    cfg = get_settings()
    return {
        "ok": True,
        "extract_model": cfg.extract_model,
        "correct_model": cfg.correct_model,
        "decision_model": cfg.decision_model,
        "gemini_configured": bool(cfg.gemini_api_key),
        "tavily_configured": bool(cfg.tavily_api_key),
        "storage_backend": "firestore" if cfg.firestore_database_id else "sqlite",
        "max_claims": cfg.max_claims,
        "review_confidence_threshold": cfg.review_confidence_threshold,
    }


@app.post("/api/verify/stream")
async def verify_stream(request: Request) -> StreamingResponse:
    """Stream verification progress and per-claim results using Server-Sent Events."""
    content_type = (request.headers.get("content-type") or "").lower()
    text = ""
    documents: list[DocumentInput] = []

    if "multipart/form-data" in content_type:
        form = await request.form()
        text = str(form.get("text") or "").strip()
        uploads = [v for v in form.getlist("files") if isinstance(v, UploadFile) or hasattr(v, "read")]
        if len(uploads) > _MAX_UPLOAD_FILES:
            raise HTTPException(status_code=400, detail=f"Maximum {_MAX_UPLOAD_FILES} files allowed.")
        for up in uploads:
            name = (getattr(up, "filename", None) or "upload.txt").strip()
            ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext not in _ALLOWED_EXTENSIONS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported file type for '{name}'. Allowed: .txt, .md, .pdf.",
                )
            raw = await up.read()
            if len(raw) > _MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=f"File '{name}' exceeds 5 MB limit.")
            extracted = _extract_upload_text(name, raw)
            if extracted:
                documents.append(DocumentInput(name=name, text=extracted))
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON body must be an object.")
        text = str(body.get("text") or "").strip()
        for doc in body.get("documents") or []:
            if isinstance(doc, dict) and doc.get("text"):
                documents.append(
                    DocumentInput(name=str(doc.get("name") or "document.txt"), text=str(doc["text"]))
                )

    if not text:
        raise HTTPException(status_code=400, detail="Input text cannot be empty.")

    cfg = get_settings()
    store = create_store(cfg)

    async def _event_generator() -> AsyncIterator[str]:
        try:
            async for ev in run_pipeline_stream(
                text=text,
                documents=documents,
                settings=cfg,
                cache=store,
            ):
                if await request.is_disconnected():
                    break
                yield _format_sse(ev.event, ev.data)
        except GeminiConfigError as exc:
            yield _format_sse("error", {"message": str(exc)})
        except Exception as exc:
            yield _format_sse("error", {"message": f"Pipeline failed: {type(exc).__name__}: {exc}"})

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/review")
def list_review_queue(
    status: Literal["pending", "accepted", "overridden"] | None = Query(default=None),
) -> dict:
    """List escalated claims in the Human Review queue."""
    store = _get_store()
    items = store.list_reviews(status=status)
    return {"items": items, "count": len(items)}


@app.post("/api/review/{item_id}")
def act_on_review_item(item_id: str, body: ReviewActionRequest) -> dict:
    """Accept or override a claim verdict in the persisted review queue."""
    if body.action == "override" and body.reviewer_verdict is None:
        raise HTTPException(
            status_code=400,
            detail="reviewer_verdict is required when action is 'override'.",
        )
    store = _get_store()
    updated = store.update_review(
        item_id=item_id,
        action=body.action,
        reviewer_verdict=body.reviewer_verdict,
        note=body.note.strip(),
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Review item '{item_id}' not found.")
    return {"item": updated}


# Single-service Cloud Run support: serve built React SPA when frontend/dist exists.
if _DIST_DIR.exists():
    _assets_dir = _DIST_DIR / "assets"
    if _assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(_assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found.")
        candidate = (_DIST_DIR / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(_DIST_DIR):
            return FileResponse(str(candidate))
        return FileResponse(str(_DIST_DIR / "index.html"))
