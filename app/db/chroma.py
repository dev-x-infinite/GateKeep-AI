import uuid
import chromadb
from chromadb.config import Settings as ChromaSettings

from app.core.config import settings
from app.services.bm25 import BM25, reciprocal_rank_fusion
from app.services.chunker import TextChunk
from app.services.reranker import rerank_chunks

# Initialize ChromaDB persistent client pointing to our local folder
chroma_client = chromadb.PersistentClient(
    path=settings.CHROMA_PERSIST_DIR,
    settings=ChromaSettings(anonymized_telemetry=False),
)

COLLECTION_NAME = "production_rag_collection"

# Get or create the unified collection with cosine similarity
rag_collection = chroma_client.get_or_create_collection(
    name=COLLECTION_NAME,
    metadata={"hnsw:space": "cosine"}
)


def add_chunks_to_vector_db(
    chunks: list[TextChunk],
    embeddings: list[list[float]],
    user_id: uuid.UUID,
    document_id: uuid.UUID,
    filename: str,
) -> None:
    """
    Inserts chunks, precomputed embeddings, and structured metadata into ChromaDB.
    """
    if not chunks:
        return

    ids: list[str] = []
    documents: list[str] = []
    metadatas: list[dict] = []

    for chunk in chunks:
        # Unique ID per chunk
        ids.append(f"{document_id}_{chunk.chunk_index}")
        documents.append(chunk.text)
        metadatas.append(
            {
                "user_id": str(user_id),
                "document_id": str(document_id),
                "filename": filename,
                "page": chunk.page_number,
                "section": chunk.section,
                "chunk_index": chunk.chunk_index,
            }
        )

    rag_collection.add(
        ids=ids,
        embeddings=embeddings,
        documents=documents,
        metadatas=metadatas,
    )


def delete_document_from_vector_db(document_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """
    Deletes all vector embeddings belonging to a document,
    filtered by user_id to ensure tenant isolation.
    """
    rag_collection.delete(
        where={
            "$and": [
                {"document_id": {"$eq": str(document_id)}},
                {"user_id": {"$eq": str(user_id)}},
            ]
        }
    )


def query_vector_db(
    query_embedding: list[float],
    user_id: uuid.UUID,
    top_k: int = 5,
) -> list[dict]:
    """
    Searches ChromaDB for the closest chunks to the query vector,
    strictly filtered to only retrieve chunks belonging to the requesting user.
    """
    total_count = rag_collection.count()
    if total_count == 0:
        return []

    # Ensure we don't request more results than exist in the collection
    n_results = min(top_k, total_count)

    results = rag_collection.query(
        query_embeddings=[query_embedding],
        n_results=n_results,
        where={"user_id": {"$eq": str(user_id)}},
    )

    extracted_results: list[dict] = []
    ids = results.get("ids", [[]])[0]
    documents = results.get("documents", [[]])[0]
    metadatas = results.get("metadatas", [[]])[0]

    for chunk_id, doc_text, metadata in zip(ids, documents, metadatas):
        extracted_results.append(
            {
                "id": chunk_id,
                "text": doc_text,
                "filename": metadata.get("filename", "unknown"),
                "page": metadata.get("page", 1),
                "section": metadata.get("section", "General"),
                "chunk_index": metadata.get("chunk_index", 0),
            }
        )

    return extracted_results


def get_all_user_chunks(user_id: uuid.UUID) -> list[dict]:
    """
    Retrieves all indexed chunks belonging to a user from ChromaDB.
    """
    total_count = rag_collection.count()
    if total_count == 0:
        return []

    results = rag_collection.get(
        where={"user_id": {"$eq": str(user_id)}},
        include=["documents", "metadatas"],
    )

    ids = results.get("ids", [])
    documents = results.get("documents", [])
    metadatas = results.get("metadatas", [])

    chunks: list[dict] = []
    for chunk_id, doc_text, metadata in zip(ids, documents, metadatas):
        chunks.append(
            {
                "id": chunk_id,
                "text": doc_text,
                "filename": metadata.get("filename", "unknown"),
                "page": metadata.get("page", 1),
                "section": metadata.get("section", "General"),
                "chunk_index": metadata.get("chunk_index", 0),
            }
        )
    return chunks


def hybrid_search(
    query_text: str,
    query_embedding: list[float],
    user_id: uuid.UUID,
    top_k: int = 5,
    candidate_k: int = 20,
    enable_rerank: bool = True,
) -> list[dict]:
    """
    Two-Stage Hybrid Search & Reranking:
    1. Stage 1 (High Recall): Retrieve top candidate_k (default 20) chunks combining
       dense vector search and sparse BM25 keyword search, merged with Reciprocal Rank Fusion (RRF).
    2. Stage 2 (High Precision): Reranks candidate_k chunks down to top_k (default 5)
       using Gemini Flash cross-encoder scoring.
    """
    # 1. Retrieve dense vector candidates (retrieve candidate_k)
    vector_candidates = query_vector_db(query_embedding, user_id, top_k=candidate_k)

    # 2. Retrieve all user chunks to run BM25 keyword matching
    all_chunks = get_all_user_chunks(user_id)
    if not all_chunks:
        candidates = vector_candidates[:candidate_k]
        if enable_rerank and candidates:
            return rerank_chunks(query=query_text, chunks=candidates, top_k=top_k)
        return candidates[:top_k]

    bm25 = BM25(all_chunks)
    bm25_candidates = bm25.get_ranked_results(query_text, top_k=candidate_k)

    # Fallback paths if either search returns zero results
    if not bm25_candidates:
        candidates = vector_candidates[:candidate_k]
    elif not vector_candidates:
        candidates = bm25_candidates[:candidate_k]
    else:
        # 3. Merge dense and sparse candidate lists using Reciprocal Rank Fusion (RRF)
        candidates = reciprocal_rank_fusion(
            vector_results=vector_candidates,
            bm25_results=bm25_candidates,
            k=60,
            top_k=candidate_k,
        )

    # 4. Stage 2: Rerank the top 20 candidates down to top_k using Gemini Flash
    if enable_rerank and candidates:
        return rerank_chunks(query=query_text, chunks=candidates, top_k=top_k)

    return candidates[:top_k]


