from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from app.api.v1.auth import router as auth_router
from app.api.v1.documents import router as documents_router
from app.api.v1.rag import router as rag_router
from app.api.v1.conversations import router as conversations_router

app = FastAPI(
    title="Production RAG API",
    version="1.0.0",
    description="Production-grade RAG application with FastAPI, PostgreSQL, ChromaDB, and Gemini.",
)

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
