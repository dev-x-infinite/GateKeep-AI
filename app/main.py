import logging
import time
import uuid
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.core.logging import request_id_ctx, setup_logging
from app.api.v1.auth import router as auth_router
from app.api.v1.documents import router as documents_router
from app.api.v1.rag import router as rag_router
from app.api.v1.conversations import router as conversations_router

# Initialize structured JSON logging before creating the FastAPI app
setup_logging(settings.LOG_LEVEL)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Production RAG API",
    version="1.0.0",
    description="Production-grade RAG application with FastAPI, PostgreSQL, ChromaDB, and Gemini.",
)


@app.middleware("http")
async def structured_request_logging_middleware(request: Request, call_next):
    """
    Assigns a correlation request_id to every request, measures latency,
    emits a structured JSON access log, and sets X-Request-ID on the response.
    """
    req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    token = request_id_ctx.set(req_id)
    start_time = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception:
        duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
        logger.exception(
            "Unhandled request exception",
            extra={
                "method": request.method,
                "path": request.url.path,
                "duration_ms": duration_ms,
                "client_ip": request.client.host if request.client else "unknown",
            },
        )
        request_id_ctx.reset(token)
        raise

    duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
    response.headers["X-Request-ID"] = req_id
    logger.info(
        "HTTP request completed",
        extra={
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
            "client_ip": request.client.host if request.client else "unknown",
        },
    )
    request_id_ctx.reset(token)
    return response

# Register routers
app.include_router(auth_router, prefix="/api/v1")
app.include_router(documents_router, prefix="/api/v1")
app.include_router(conversations_router, prefix="/api/v1")
app.include_router(rag_router, prefix="/api/v1")


@app.get("/health")
def health_check():
    """Simple health check endpoint."""
    return {"status": "healthy"}


# Mount static frontend Single Page Application (HTML/CSS/JS)
app.mount("/", StaticFiles(directory="app/static", html=True), name="static")
