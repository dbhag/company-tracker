import asyncio
import threading
from pathlib import Path
from typing import AsyncGenerator

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from src import database, pipeline

app = FastAPI(title="AI Startup Tracker")

STATIC_DIR = Path(__file__).parent.parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

database.init_db()

# Shared state for SSE progress streaming
_pipeline_lock = threading.Lock()
_pipeline_log: list[str] = []
_pipeline_running = False


@app.get("/", response_class=HTMLResponse)
def root():
    return (STATIC_DIR / "index.html").read_text()


@app.get("/companies")
def get_companies(
    min_amount: float = Query(5_000_000, ge=0),
    min_headcount: int = Query(15, ge=0),
    ai_only: bool = Query(False),
    days_back: int = Query(90, ge=1, le=365),
    search: str = Query(""),
):
    companies = database.query_companies(
        min_amount=min_amount,
        min_headcount=min_headcount,
        ai_only=ai_only,
        days_back=days_back,
        search=search,
    )
    return {"companies": companies, "count": len(companies)}


@app.get("/stats")
def get_stats():
    return database.get_stats()


@app.post("/run")
def run_pipeline(days_back: int = Query(90)):
    global _pipeline_running, _pipeline_log

    with _pipeline_lock:
        if _pipeline_running:
            return {"status": "already_running"}
        _pipeline_running = True
        _pipeline_log = []

    def _worker():
        global _pipeline_running
        try:
            for msg in pipeline.run(days_back=days_back):
                with _pipeline_lock:
                    _pipeline_log.append(msg)
        finally:
            with _pipeline_lock:
                _pipeline_running = False

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    return {"status": "started"}


@app.get("/run/status")
def pipeline_status():
    with _pipeline_lock:
        return {
            "running": _pipeline_running,
            "log": list(_pipeline_log),
        }


@app.get("/run/stream")
async def pipeline_stream():
    """SSE endpoint — streams pipeline log lines as they appear."""
    async def event_gen() -> AsyncGenerator[str, None]:
        sent = 0
        while True:
            with _pipeline_lock:
                lines = _pipeline_log[sent:]
                running = _pipeline_running
            for line in lines:
                yield f"data: {line}\n\n"
                sent += 1
            if not running and sent >= len(_pipeline_log):
                yield "data: [DONE]\n\n"
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(event_gen(), media_type="text/event-stream")
