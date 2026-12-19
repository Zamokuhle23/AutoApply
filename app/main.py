from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import ROUTERS
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import configure_logging, get_logger
from app.db.session import init_db
from app.services.browser.manager import manager as browser_manager
from app.workers.scheduler import scheduler_loop

settings = get_settings()
log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    settings.ensure_dirs()
    init_db()
    stop_event = asyncio.Event()
    task: asyncio.Task | None = None
    if settings.enable_scheduler:
        task = asyncio.create_task(scheduler_loop(stop_event))
    log.info("AutoApply started on %s:%s", settings.host, settings.port)
    try:
        yield
    finally:
        stop_event.set()
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        for session in list(browser_manager.sessions.values()):
            await browser_manager.close(session)


app = FastAPI(
    title="AutoApply",
    description="Local-first autonomous job search and application assistant",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    log.info("Handled error on %s: %s", request.url.path, exc.message)
    return JSONResponse(
        status_code=exc.status_code, content={"detail": exc.message, "code": exc.code}
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    issues = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", []) if part != "body")
        issues.append(f"{location}: {error.get('msg')}" if location else str(error.get("msg")))
    return JSONResponse(
        status_code=422,
        content={"detail": "; ".join(issues) or "Invalid request.", "code": "validation_failed"},
    )


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    log.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "detail": "An unexpected error occurred. Check the server logs for details.",
            "code": "internal_error",
        },
    )


for router in ROUTERS:
    app.include_router(router)


_dist = settings.frontend_dist
_index = _dist / "index.html"
if _index.exists():
    assets = _dist / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        candidate = (_dist / full_path).resolve()
        if full_path and _dist.resolve() in candidate.parents and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(_index)

else:

    @app.get("/", include_in_schema=False)
    def dev_index() -> HTMLResponse:
        return HTMLResponse(
            """
            <html><body style="font-family:system-ui;max-width:620px;margin:80px auto;line-height:1.6">
            <h1>AutoApply API is running</h1>
            <p>The frontend has not been built yet. Run:</p>
            <pre>cd app/frontend
npm install
npm run build</pre>
            <p>Or run the dev server with <code>npm run dev</code> and open
            <a href="http://localhost:5173">http://localhost:5173</a>.</p>
            <p>API docs: <a href="/docs">/docs</a> | Health: <a href="/api/health">/api/health</a></p>
            </body></html>
            """
        )
