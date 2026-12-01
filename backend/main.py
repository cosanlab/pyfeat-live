"""FastAPI app factory for pyfeat-live v2.

Spawned by ``sidecar.py`` at Tauri launch via:
    uvicorn.run("backend.main:app", host=..., port=...)

This module owns app construction; per-feature routes live in
``backend/routers/*.py`` and are wired up here.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import pyfeatlive_core
from backend.routers import system as system_router
from backend.routers import live as live_router
from backend.routers import sessions as sessions_router
from backend.routers import identities as identities_router
from backend.routers import annotations as annotations_router
from backend.routers import presets as presets_router
from backend.routers import analyze as analyze_router


def create_app() -> FastAPI:
    """Build a new FastAPI app. Used by tests and the runtime entry."""
    # Capture recent logs in a ring buffer so the UI can show/download them.
    import logging
    from backend import logbuffer
    logbuffer.install()
    logging.getLogger("pyfeatlive").info(
        "backend started — pyfeat-live v%s", pyfeatlive_core.__version__
    )

    @contextlib.asynccontextmanager
    async def _lifespan(app: FastAPI):
        yield
        # The experimental LivePortrait renderer may own worker processes; stop them with the app.
        sess = getattr(app.state, "generate_liveportrait", None)
        if sess is not None and hasattr(sess, "close"):
            sess.close()

    app = FastAPI(
        lifespan=_lifespan,
        title="pyfeat-live v2",
        version=pyfeatlive_core.__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    # CORS origins:
    #  - Vite dev server (browser dev).
    #  - The Tauri webview's own scheme: the splash (setup.html, loaded as
    #    tauri://localhost) polls http://127.0.0.1:<port>/api/system/health
    #    cross-origin to know when to redirect into the app. Without the
    #    tauri origin allowed, that poll is CORS-blocked and the splash
    #    hangs on "waiting for the runtime" even though the backend is up.
    #    Once redirected, the SPA is same-origin so CORS no longer applies.
    app.add_middleware(
        CORSMiddleware,
        # Exact, known origins only (this backend binds 127.0.0.1 and is
        # reached by two things: the Vite dev server in browser dev, and the
        # Tauri webview's splash poll). The webview's custom scheme is
        # tauri://localhost on macOS/Linux and http(s)://tauri.localhost on
        # Windows. No wildcards.
        allow_origins=[
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Live session state lives for the app's lifetime.
    from backend.live_state import LiveSession
    app.state.live = LiveSession()
    import asyncio as _asyncio
    app.state.generate_lock = _asyncio.Lock()

    from pyfeatlive_core.analyze_queue import AnalyzeQueue
    app.state.analyze_queue = AnalyzeQueue()
    app.state.analyze_runner_task = None
    app.state.analyze_paused = False
    app.state.analyze_subscribers = []          # list[asyncio.Queue]
    # threading.Event for the currently-running item; the runner sets
    # this before each item and clears it after. /stop and the per-row
    # X handler signal it to interrupt the in-flight item.
    app.state.analyze_current_cancel = None     # threading.Event | None
    app.state.analyze_current_item_id = None    # str | None

    app.include_router(system_router.router)
    app.include_router(live_router.router)
    app.include_router(sessions_router.router)
    app.include_router(identities_router.router)
    app.include_router(annotations_router.router)
    app.include_router(presets_router.router)
    app.include_router(analyze_router.router)
    from backend.routers import generate as generate_router
    app.include_router(generate_router.router)

    from backend.routers import studio as studio_router
    app.include_router(studio_router.router)

    # ----- Frontend serving --------------------------------------------
    # The built Svelte SPA lives at this path. Set PYFEAT_FRONTEND_DIST
    # to override (used in tests and in the Tauri bundle where the
    # frontend is bundled as a sibling resource of the sidecar).
    default_dist = Path(__file__).resolve().parent.parent / "tauri" / "dist"
    dist_path = Path(os.environ.get("PYFEAT_FRONTEND_DIST") or default_dist)

    if dist_path.exists() and (dist_path / "index.html").is_file():
        # SPA fallback: anything not matched by /api/* and not an actual
        # file under dist returns index.html so the client-side router
        # can handle the URL. Implemented as an explicit catch-all
        # AFTER mounting StaticFiles so real assets win.
        app.mount(
            "/assets",
            StaticFiles(directory=dist_path / "assets"),
            name="frontend-assets",
        )

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str) -> FileResponse:
            # /api/* are matched earlier by the routers; this only fires
            # for unmatched non-/api paths. Always return index.html.
            # no-store on index.html: the hashed /assets are immutable and
            # cache fine, but index.html points at the current hashes — if the
            # browser serves a stale index.html it loads an old bundle. During
            # dev iteration that silently masks rebuilds, so never cache it.
            return FileResponse(
                dist_path / "index.html",
                headers={"Cache-Control": "no-store, must-revalidate"},
            )

    return app


# Module-level app for uvicorn to import via "backend.main:app".
app = create_app()
