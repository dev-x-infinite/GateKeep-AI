# Production RAG Application - Complete Architecture & Codebase Guide

This document provides a comprehensive, production-grade architectural breakdown of all files in this project. It outlines the exact responsibility, inputs, outputs, and design rationale for every single file.

---

## 📁 System Architecture Overview

```mermaid
flowchart TD
    Client["Client / Swagger UI"]

    subgraph "FastAPI Application (app/)"
        Main["app/main.py\n(App Entrypoint & Router Registry)"]
        
        subgraph "API Layer (app/api/)"
            Deps["app/api/deps.py\n(HTTPBearer Auth Dependency)"]
            AuthRoutes["app/api/v1/auth.py\n(/register, /login, /me)"]
            DocRoutes["app/api/v1/documents.py\n(/upload, GET, DELETE)"]
            RagRoutes["app/api/v1/rag.py\n(/query)"]
        end

        subgraph "Schemas / DTOs (app/schemas/)"
            UserSchemas["app/schemas/user.py"]
            DocSchemas["app/schemas/document.py"]
            RagSchemas["app/schemas/rag.py"]
        end

        subgraph "Core Utilities (app/core/)"
            Config["app/core/config.py\n(pydantic-settings)"]
            Security["app/core/security.py\n(bcrypt & JWT)"]
        end

        subgraph "Services Layer (app/services/)"
            Extractor["app/services/extractor.py\n(PDF/TXT Parsing)"]
            Chunker["app/services/chunker.py\n(Sliding Window & Section Tracking)"]
            BM25Service["app/services/bm25.py\n(Okapi BM25 & Reciprocal Rank Fusion)"]
            Reranker["app/services/reranker.py\n(Gemini Flash Listwise Reranker)"]
            Gemini["app/services/gemini.py\n(Embeddings & Generation)"]
        end

        subgraph "Database Layer (app/db/ & app/models/)"
            Session["app/db/session.py\n(Engine & get_db)"]
            Base["app/db/base.py\n(DeclarativeBase)"]
            UserModel["app/models/user.py\n(users table)"]
            DocModel["app/models/document.py\n(documents table)"]
            ChromaStore["app/db/chroma.py\n(ChromaDB Persistent Client)"]
        end
    end

    subgraph "Storage & External APIs"
        Postgres[("PostgreSQL\n(Relational Metadata)")]
        Chroma[("ChromaDB Disk Folder\n(768-dim Vectors)")]
        GeminiAPI["Google Gemini Cloud API\n(Embeddings & Flash LLM)"]
    end

    Client --> Main
    Main --> AuthRoutes & DocRoutes & RagRoutes
    AuthRoutes & DocRoutes & RagRoutes --> Deps
    Deps --> Security & UserModel & Session

    DocRoutes --> Extractor --> Chunker --> Gemini --> ChromaStore
    DocRoutes --> DocModel & Session --> Postgres
    ChromaStore --> Chroma

    RagRoutes --> Gemini --> GeminiAPI
    RagRoutes --> ChromaStore --> Chroma
```

---

## 🗂️ File-by-File Breakdown

### 1. Root Configuration & Dependencies

| File | Purpose & Responsibilities |
|---|---|
| [requirements.txt](file:///c:/Coding/Production-Rag/requirements.txt) | **Dependency Manifest**: Pins exact production versions for FastAPI, Uvicorn, SQLAlchemy 2.0, Alembic, Passlib, Bcrypt, Python-JOSE, PyPDF, ChromaDB, and Google-GenAI. |
| [.gitignore](file:///c:/Coding/Production-Rag/.gitignore) | **Git Ignore Rules**: Excludes `.env` secrets, `venv/`, compiled bytecode, local `chroma_db/` persistent files, and IDE caches from Git. |
| [.env](file:///c:/Coding/Production-Rag/.env) | **Active Environment Secrets**: Contains real local PostgreSQL credentials (with URL-encoded passwords), JWT secret keys, and the active `GEMINI_API_KEY`. (Never committed to public version control). |
| [.env.example](file:///c:/Coding/Production-Rag/.env.example) | **Environment Template**: Clean template for other developers and CI/CD pipelines showing required environment variables and sensible defaults. |
| [alembic.ini](file:///c:/Coding/Production-Rag/alembic.ini) | **Alembic Engine Configuration**: Controls script location (`alembic/`), console logging formatters, and migration file naming rules. |

---

### 2. Database Migrations (`alembic/`)

| File | Purpose & Responsibilities |
|---|---|
| [alembic/env.py](file:///c:/Coding/Production-Rag/alembic/env.py) | **Migration Runtime Harness**: Dynamically injects `settings.DATABASE_URL` into Alembic, imports all SQLAlchemy models to register them with `Base.metadata`, and provides online/offline database migration execution. |
| [alembic/script.py.mako](file:///c:/Coding/Production-Rag/alembic/script.py.mako) | **Migration Template**: Jinja/Mako template used whenever `alembic revision` generates a new Python migration script. |
| [alembic/versions/001_create_users_table.py](file:///c:/Coding/Production-Rag/alembic/versions/001_create_users_table.py) | **Users Migration**: Creates the `users` table with UUID primary key, indexed unique `email`, `hashed_password`, and UTC `created_at`. Includes full `upgrade()` and `downgrade()` methods. |
| [alembic/versions/002_create_documents_table.py](file:///c:/Coding/Production-Rag/alembic/versions/002_create_documents_table.py) | **Documents Migration**: Creates the `documents` table linked to `users.id` via Foreign Key with `CASCADE` delete, status column (`processing`, `ready`, `failed`), `chunk_count`, and created timestamp. |
| [alembic/versions/003_create_chat_history_tables.py](file:///c:/Coding/Production-Rag/alembic/versions/003_create_chat_history_tables.py) | **Chat History Migration**: Creates the `conversations` and `messages` tables with cascading foreign keys, JSON source storage, and timestamps. |
| [alembic/versions/004_create_refresh_tokens_table.py](file:///c:/Coding/Production-Rag/alembic/versions/004_create_refresh_tokens_table.py) | **Refresh & Revoked Tokens Migration**: Creates `refresh_tokens` (SHA-256 hashed refresh tokens with rotation/revocation) and `revoked_access_tokens` (`jti` blacklist for immediate logout). |

---

### 3. Application Core (`app/core/`)

| File | Purpose & Responsibilities |
|---|---|
| [app/core/config.py](file:///c:/Coding/Production-Rag/app/core/config.py) | **Centralized Settings**: Uses `pydantic-settings` to parse and validate `.env` variables at application boot. Exposes a typed singleton `settings` object (`settings.DATABASE_URL`, `settings.GEMINI_API_KEY`, `settings.LLM_MODEL`, `settings.LOG_LEVEL`). Prevents the app from starting if any required secret is missing. |
| [app/core/security.py](file:///c:/Coding/Production-Rag/app/core/security.py) | **Cryptography & Token Logic**: Configures `passlib.context.CryptContext` with `bcrypt` for password hashing (`get_password_hash`, `verify_password`), signs short-lived JWT access tokens with `jti` (`create_access_token`), and generates/hashes opaque refresh tokens (`create_refresh_token`, `hash_token`). |
| [app/core/logging.py](file:///c:/Coding/Production-Rag/app/core/logging.py) | **Structured JSON Logging**: Configures `JsonFormatter` and `request_id_ctx` (`ContextVar`) so every log line across the app and Uvicorn emits structured JSON with `timestamp`, `level`, `request_id`, and extra metadata. |
| [app/core/rate_limiter.py](file:///c:/Coding/Production-Rag/app/core/rate_limiter.py) | **Sliding-Window Rate Limiter**: Thread-safe in-memory `SlidingWindowRateLimiter` and `rate_limit(...)` FastAPI dependency enforcing per-IP/per-scope quotas with HTTP `429` and `Retry-After` headers. |

---

### 4. Database Setup & Vector Store (`app/db/`)

| File | Purpose & Responsibilities |
|---|---|
| [app/db/base.py](file:///c:/Coding/Production-Rag/app/db/base.py) | **Declarative Base**: Declares `class Base(DeclarativeBase)` using SQLAlchemy 2.0 modern declarative mapping. Maintains the unified catalog of all relational tables and columns. |
| [app/db/session.py](file:///c:/Coding/Production-Rag/app/db/session.py) | **PostgreSQL Connection Pool**: Initializes SQLAlchemy `engine` with `pool_pre_ping=True` (resilient auto-reconnects). Creates the `SessionLocal` factory. Defines `get_db()`, a FastAPI dependency that yields a database transaction per request and guarantees session closure in a `finally:` block. |
| [app/db/chroma.py](file:///c:/Coding/Production-Rag/app/db/chroma.py) | **ChromaDB Vector Store & Hybrid Search Adapter**: Configures `chromadb.PersistentClient` targeting `./chroma_db` with cosine similarity (`hnsw:space: cosine`). Implements `add_chunks_to_vector_db`, `delete_document_from_vector_db`, `get_all_user_chunks`, `query_vector_db`, and `hybrid_search` (executes dense vector query in parallel with BM25 keyword query over the user's chunk collection and merges with RRF). |

---

### 5. Relational Domain Models (`app/models/`)

| File | Purpose & Responsibilities |
|---|---|
| [app/models/user.py](file:///c:/Coding/Production-Rag/app/models/user.py) | **User Entity**: SQLAlchemy 2.0 model for the `users` table. Defines UUID primary key (`uuid.uuid4`), unique indexed `email`, `hashed_password`, `created_at`, and a one-to-many relationship (`documents`) with `cascade="all, delete-orphan"`. |
| [app/models/document.py](file:///c:/Coding/Production-Rag/app/models/document.py) | **Document Entity**: SQLAlchemy 2.0 model for the `documents` table. Defines `DocumentStatus` enum (`processing`, `ready`, `failed`), `user_id` foreign key with index, `filename`, `chunk_count`, and `created_at`. Back-populates `user`. |
| [app/models/conversation.py](file:///c:/Coding/Production-Rag/app/models/conversation.py) | **Conversation & Message Entities**: Models for `conversations` (user-scoped threads) and `messages` (ordered turns with `role`, `content`, and JSON `sources`). |
| [app/models/refresh_token.py](file:///c:/Coding/Production-Rag/app/models/refresh_token.py) | **Refresh & Revoked Token Entities**: `RefreshToken` (hashed refresh tokens for rotation) and `RevokedAccessToken` (`jti` blacklist for immediate logout). |

---

### 6. Data Transfer Objects / Schemas (`app/schemas/`)

| File | Purpose & Responsibilities |
|---|---|
| [app/schemas/user.py](file:///c:/Coding/Production-Rag/app/schemas/user.py) | **Auth DTOs**: Pydantic models for user operations: `UserCreate` (email, min 6-char password), `LoginRequest` (email, password), `Token` (access_token, token_type), and `UserResponse` (id, email, created_at - strictly omitting password hash for data privacy). |
| [app/schemas/document.py](file:///c:/Coding/Production-Rag/app/schemas/document.py) | **Document DTOs**: `DocumentResponse` model with `from_attributes=True` for serializing SQLAlchemy `Document` rows to JSON. |
| [app/schemas/conversation.py](file:///c:/Coding/Production-Rag/app/schemas/conversation.py) | **Conversation DTOs**: `ConversationCreate`, `ConversationResponse` (summary for sidebar), `ConversationDetailResponse` (with messages array), `ChatRequest`, and `ChatResponse`. |
| [app/schemas/rag.py](file:///c:/Coding/Production-Rag/app/schemas/rag.py) | **RAG Query DTOs**: `QueryRequest` (question string, top_k parameter), `SourceItem` (filename, page, chunk text, chunk index), and `QueryResponse` (answer, list of sources). |

---

### 7. Core Ingestion & AI Services (`app/services/`)

| File | Purpose & Responsibilities |
|---|---|
| [app/services/extractor.py](file:///c:/Coding/Production-Rag/app/services/extractor.py) | **File Text Extractor**: Pure Python parser using `pypdf` and stream I/O. Supports `.pdf` and `.txt`. Preserves 1-based `page_number` for each extracted page so downstream citations can accurately cite pages. Rejects scanned/empty files early. |
| [app/services/chunker.py](file:///c:/Coding/Production-Rag/app/services/chunker.py) | **Recursive Chunker with Section Tracking**: Hierarchical recursive splitter (`\n\n`, `\n`, `. `, ` `) with configurable overlap. Detects section headings (Markdown `#`, numbered `1.1`, all-caps labels) and attaches both `section` and `page_number` to metadata for citation accuracy. |
| [app/services/bm25.py](file:///c:/Coding/Production-Rag/app/services/bm25.py) | **Okapi BM25 & Reciprocal Rank Fusion**: Zero-dependency pure Python keyword ranking engine implementing BM25 term weighting ($k_1=1.5, b=0.75$) with IDF scoring, plus Reciprocal Rank Fusion (`reciprocal_rank_fusion` with $k=60$) to merge dense vector ranks with sparse keyword ranks. |
| [app/services/reranker.py](file:///c:/Coding/Production-Rag/app/services/reranker.py) | **Two-Stage Listwise Reranker**: Evaluates top 20 Hybrid Search candidates against the user query in a single structured JSON call to `gemini-2.5-flash`, scoring each 0.0–10.0 and returning the top 5 highest-precision chunks (with exponential backoff & graceful fallback). |
| [app/services/gemini.py](file:///c:/Coding/Production-Rag/app/services/gemini.py) | **Google GenAI Client Wrapper**: Uses the official `google-genai` SDK. Implements `embed_texts` (768-dim embeddings in batches of 10 with `RETRIEVAL_DOCUMENT`), `embed_query` (with `RETRIEVAL_QUERY`), and `generate_rag_answer` (using `gemini-2.5-flash`). Wrapped in exponential backoff retry to handle free-tier API rate limits. |

---

### 8. API Layer & Endpoints (`app/api/`)

| File | Purpose & Responsibilities |
|---|---|
| [app/api/deps.py](file:///c:/Coding/Production-Rag/app/api/deps.py) | **Authentication Dependency**: Uses FastAPI's `HTTPBearer` to extract the Bearer token from the `Authorization` header. Decodes JWT, validates claims, checks user existence in PostgreSQL, and injects `current_user: User` into protected routes. |
| [app/api/v1/auth.py](file:///c:/Coding/Production-Rag/app/api/v1/auth.py) | **Auth Router**: Endpoints: `POST /api/v1/auth/register`, `POST /api/v1/auth/login` (issues access + refresh tokens), `POST /api/v1/auth/refresh` (rotates refresh tokens with reuse detection), `POST /api/v1/auth/logout` (revokes refresh token & blacklists access `jti`), and `GET /api/v1/auth/me`. |
| [app/api/v1/documents.py](file:///c:/Coding/Production-Rag/app/api/v1/documents.py) | **Document Management Router**: `POST /api/v1/documents/upload` (orchestrates upload -> extract -> chunk -> embed -> store), `GET /api/v1/documents` (lists user documents with case-insensitive `?filename=` search via PostgreSQL `ILIKE`), and `DELETE /api/v1/documents/{id}` (dual-store deletion: purges vectors from ChromaDB and row from PostgreSQL). |
| [app/api/v1/conversations.py](file:///c:/Coding/Production-Rag/app/api/v1/conversations.py) | **Conversation Management & Multi-Turn Chat Router**: `POST /conversations` (create thread), `GET /conversations` (list threads), `GET /conversations/{id}` (fetch thread with full history), `DELETE /conversations/{id}` (cascading delete), and `POST /conversations/{id}/messages` (multi-turn conversational RAG). |
| [app/api/v1/rag.py](file:///c:/Coding/Production-Rag/app/api/v1/rag.py) | **RAG Query Router**: `POST /api/v1/rag/query` (standard JSON answer with sources) and `POST /api/v1/rag/query/stream` (real-time token streaming over Server-Sent Events with immediate source emissions). |

---

### 9. Application Entrypoint & Frontend

| File | Purpose & Responsibilities |
|---|---|
| [app/main.py](file:///c:/Coding/Production-Rag/app/main.py) | **FastAPI Application Entrypoint**: Initializes the `FastAPI` instance with title and metadata. Registers all sub-routers (`auth_router`, `documents_router`, `conversations_router`, `rag_router`) under `/api/v1`. Mounts the static frontend at root `/`. |
| [app/static/index.html](file:///c:/Coding/Production-Rag/app/static/index.html) | **Single-Page Application (SPA) Frontend**: Modern dark-theme UI with authentication (JWT stored in localStorage), PDF/TXT drag-and-drop document upload, conversation threads sidebar, and real-time SSE token-by-token answer streaming with interactive page and section source badges. |

---

## 🚀 How to Run and Verify the Entire Pipeline

### 1. Database Migrations
```bash
alembic upgrade head
```

### 2. Start Application Server
```bash
uvicorn app.main:app --reload
```

### 3. Interactive Documentation
Visit **`http://127.0.0.1:8000/docs`** to register, authorize with JWT, upload PDF/TXT documents, and ask questions through the `/api/v1/rag/query` endpoint.
