import json
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.api.deps import get_current_user
from app.core.rate_limiter import rate_limit
from app.db.chroma import hybrid_search
from app.models.user import User
from app.schemas.rag import QueryRequest, QueryResponse, SourceItem
from app.services.gemini import embed_query, generate_rag_answer, stream_rag_answer

router = APIRouter(prefix="/rag", tags=["rag"])


@router.post(
    "/query",
    response_model=QueryResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit(max_requests=15, window_seconds=60, scope="rag_query"))],
)
def ask_question(
    query_in: QueryRequest,
    current_user: User = Depends(get_current_user),
):
    """
    RAG Query Endpoint:
    1. Embeds the user's question using Gemini RETRIEVAL_QUERY task type.
    2. Retrieves the most relevant chunks from ChromaDB scoped strictly to the current user.
    3. Synthesizes an answer using Gemini Flash grounded in the retrieved chunks.
    4. Returns the answer along with explicit source citations (filename, page).
    """
    try:
        # 1. Compute 768-dim embedding for the user's query
        query_embedding = embed_query(query_in.question)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to embed query: {str(e)}",
        )

    # 2. Retrieve top_k chunks using Hybrid Search (Vector + BM25 with RRF)
    try:
        context_chunks = hybrid_search(
            query_text=query_in.question,
            query_embedding=query_embedding,
            user_id=current_user.id,
            top_k=query_in.top_k,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Hybrid search failed: {str(e)}",
        )

    # If no documents or chunks exist for this user
    if not context_chunks:
        return QueryResponse(
            answer=(
                "I could not find any relevant documents in your library. "
                "Please upload relevant PDF or TXT files first."
            ),
            sources=[],
        )

    # 3. Generate grounded answer using Gemini Flash
    try:
        answer = generate_rag_answer(
            question=query_in.question,
            context_chunks=context_chunks,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate answer from LLM: {str(e)}",
        )

    # 4. Build response with sources
    sources = [
        SourceItem(
            filename=c["filename"],
            page=c["page"],
            section=c.get("section", "General"),
            text=c["text"],
            chunk_index=c["chunk_index"],
        )
        for c in context_chunks
    ]

    return QueryResponse(answer=answer, sources=sources)


@router.post(
    "/query/stream",
    dependencies=[Depends(rate_limit(max_requests=15, window_seconds=60, scope="rag_stream"))],
)
def ask_question_stream(
    query_in: QueryRequest,
    current_user: User = Depends(get_current_user),
):
    """
    Streams the RAG answer token-by-token over Server-Sent Events (SSE).
    Emits structured JSON events:
    1. {"type": "sources", "sources": [...]} - emitted immediately so UI can render citations
    2. {"type": "token", "content": "..."} - emitted as each token arrives from Gemini
    3. {"type": "done"} - emitted when stream completes
    """
    try:
        query_embedding = embed_query(query_in.question)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to embed query: {str(e)}",
        )

    try:
        context_chunks = hybrid_search(
            query_text=query_in.question,
            query_embedding=query_embedding,
            user_id=current_user.id,
            top_k=query_in.top_k,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Hybrid search failed: {str(e)}",
        )

    def sse_event_generator():
        # 1. Emit sources first so the client can display citations immediately
        sources_payload = [
            {
                "filename": c["filename"],
                "page": c["page"],
                "section": c.get("section", "General"),
                "text": c["text"],
                "chunk_index": c["chunk_index"],
            }
            for c in context_chunks
        ]
        yield f"data: {json.dumps({'type': 'sources', 'sources': sources_payload})}\n\n"

        # 2. Stream tokens from Gemini Flash
        for token in stream_rag_answer(query_in.question, context_chunks):
            yield f"data: {json.dumps({'type': 'token', 'content': token})}\n\n"

        # 3. Stream completion event
        yield f"data: {json.dumps({'type': 'done'})}\n\n"

    return StreamingResponse(
        sse_event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

