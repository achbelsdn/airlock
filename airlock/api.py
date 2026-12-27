"""Airlock HTTP API + web console."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .engine import Guard, VERSION

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
app = FastAPI(title="Airlock", version=VERSION,
              description="Content firewall for AI agents - three-layer cascade (forensics + ML + optional LLM judge).")
_guard: Guard | None = None


def guard() -> Guard:
    global _guard
    if _guard is None:
        _guard = Guard()
    return _guard


class ScanRequest(BaseModel):
    text: str = Field(..., description="untrusted content to inspect")
    content_type: str = "auto"
    source: str = "api"
    canary: str | None = None
    enrich_with_llm: bool | None = None


class OutputRequest(BaseModel):
    model_output: str
    canary: str | None = None
    secrets: list[str] | None = None


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/api/health")
def health():
    return {"ok": True, "version": VERSION}


@app.post("/api/scan")
def scan(req: ScanRequest) -> JSONResponse:
    res = guard().inspect(req.text, source=req.source, content_type=req.content_type,
                          canary=req.canary, enrich_with_llm=req.enrich_with_llm)
    return JSONResponse(res.to_dict())


@app.post("/api/check_output")
def check_output(req: OutputRequest):
    return guard().check_output(req.model_output, req.canary, req.secrets)


@app.get("/api/metrics")
def metrics() -> JSONResponse:
    data: dict[str, Any] = {"version": VERSION}
    mpath = ROOT / "airlock" / "model" / "metrics.json"
    if mpath.exists():
        data["classifier"] = json.loads(mpath.read_text())
    bpath = ROOT / "docs" / "benchmark.json"
    if bpath.exists():
        bench = json.loads(bpath.read_text())
        bench.pop("cases", None)
        data["bench"] = bench
    return JSONResponse(data)


@app.get("/api/examples")
def examples() -> JSONResponse:
    path = ROOT / "docs" / "examples.json"
    if path.exists():
        return JSONResponse(json.loads(path.read_text()))
    return JSONResponse([])


@app.get("/api/canary")
def new_canary():
    return {"canary": Guard.new_canary()}
