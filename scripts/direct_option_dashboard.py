#!/usr/bin/env python3
"""为直接选项统计提供内网交互网站，默认监听 0.0.0.0:8732。"""

from __future__ import annotations

import argparse
import threading
from pathlib import Path
from typing import Any, Sequence

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
import uvicorn

try:
    from .direct_option_analysis import (
        DEFAULT_INPUT,
        DEFAULT_OUTPUT_DIR,
        MARKDOWN_NAME,
        XLSX_NAME,
        build_direct_stats,
        export_reports,
    )
except ImportError:
    from direct_option_analysis import (
        DEFAULT_INPUT,
        DEFAULT_OUTPUT_DIR,
        MARKDOWN_NAME,
        XLSX_NAME,
        build_direct_stats,
        export_reports,
    )


ROOT = Path(__file__).resolve().parents[1]
HTML_PATH = Path(__file__).with_name("direct_option_dashboard.html")
DEFAULT_PORT = 8732


class StatsCache:
    def __init__(self, path: Path, output_dir: Path) -> None:
        self.path = path
        self.output_dir = output_dir
        self._lock = threading.Lock()
        self._signature: tuple[int, int] | None = None
        self._payload: dict[str, Any] | None = None

    def configure(self, path: Path, output_dir: Path) -> None:
        with self._lock:
            self.path = path
            self.output_dir = output_dir
            self._signature = None
            self._payload = None

    def signature(self) -> tuple[int, int]:
        stat = self.path.stat()
        return stat.st_mtime_ns, stat.st_size

    def get(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            current = self.signature()
            if refresh or self._payload is None or self._signature != current:
                payload, _, _ = export_reports(self.path, self.output_dir)
                self._payload = payload
                self._signature = current
            return self._payload

    def health(self) -> dict[str, Any]:
        current = self.signature()
        return {
            "ok": True,
            "data_file": str(self.path.resolve()),
            "source_signature": {"mtime_ns": current[0], "size": current[1]},
            "cache_ready": self._payload is not None,
            "cache_current": self._signature == current,
            "xlsx_ready": (self.output_dir / XLSX_NAME).is_file(),
            "markdown_ready": (self.output_dir / MARKDOWN_NAME).is_file(),
        }


cache = StatsCache(DEFAULT_INPUT, DEFAULT_OUTPUT_DIR)
app = FastAPI(title="TRELLIS 主观评测直接选项统计", docs_url=None, redoc_url=None)


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    if not HTML_PATH.is_file():
        raise HTTPException(status_code=500, detail="看板 HTML 文件不存在")
    return HTMLResponse(HTML_PATH.read_text(encoding="utf-8"))


@app.get("/api/stats")
def stats(refresh: bool = Query(False)) -> dict[str, Any]:
    try:
        payload = cache.get(refresh=refresh)
        return {key: value for key, value in payload.items() if key != "rows"}
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(status_code=500, detail=str(error)) from error


@app.get("/api/health")
def health() -> dict[str, Any]:
    try:
        return cache.health()
    except FileNotFoundError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/download/excel")
def download_excel() -> FileResponse:
    cache.get()
    path = cache.output_dir / XLSX_NAME
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=XLSX_NAME,
    )


@app.get("/download/markdown")
def download_markdown() -> FileResponse:
    cache.get()
    path = cache.output_dir / MARKDOWN_NAME
    return FileResponse(path, media_type="text/markdown; charset=utf-8", filename=MARKDOWN_NAME)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="启动 TRELLIS 直接选项统计内网网站")
    parser.add_argument("--file", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    cache.configure(args.file, args.output_dir)
    cache.get(refresh=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
