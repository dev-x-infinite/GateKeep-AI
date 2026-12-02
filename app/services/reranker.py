import json
import logging
import time
from typing import Optional
from google.genai import types
from google.genai.errors import APIError

from app.core.config import settings
from app.services.gemini import gemini_client

logger = logging.getLogger(__name__)


def rerank_chunks(
    query: str,
    chunks: list[dict],
    top_k: int = 5,
    max_chunk_chars: int = 500,
    max_retries: int = 3,
    base_backoff_seconds: float = 2.0,
) -> list[dict]:
    """
    Reranks candidate document chunks using Gemini Flash as a cross-encoder / listwise ranker.

    Args:
        query: The user's search query or question.
        chunks: The list of candidate chunks retrieved from Stage 1 (e.g. top 20 from Hybrid Search).
        top_k: Number of highest-relevance chunks to return (default: 5).
        max_chunk_chars: Maximum characters per chunk to feed into the reranker to conserve tokens.

    Returns:
        Top `top_k` chunks sorted by `rerank_score` descending, with `rerank_score` and `rerank_reason` attached.
    """
    if not chunks:
        return []

    # If we already have fewer or equal chunks than requested, no need to rerank
    if len(chunks) <= top_k:
        return chunks

    # 1. Format candidate chunks for the reranking prompt
    candidate_prompts: list[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        # Truncate very long chunks to keep reranking fast and cost-effective
        snippet = chunk.get("text", "")[:max_chunk_chars].replace("\n", " ")
        candidate_prompts.append(
            f"[{idx}] ID: {chunk.get('id', idx)}\n"
            f"File: {chunk.get('filename')} | Page: {chunk.get('page')} | Section: {chunk.get('section', 'General')}\n"
            f"Excerpt: {snippet}\n"
        )

    formatted_candidates = "\n".join(candidate_prompts)

    rerank_system_instruction = (
        "You are an expert search reranker for a Retrieval-Augmented Generation (RAG) system.\n"
        "Your task is to evaluate a list of candidate document excerpts and score how relevant each is "
        "to answering the user's specific query.\n\n"
        "Scoring criteria:\n"
        "- 10.0: Contains the direct, explicit answer to the query.\n"
        "- 7.0 - 9.0: Highly relevant background context that directly supports the answer.\n"
        "- 4.0 - 6.0: Tangentially related topic or partial match.\n"
        "- 0.0 - 3.0: Irrelevant, noisy, or does not address the query.\n\n"
        "Return a valid JSON array of objects with keys: 'index' (int), 'score' (float 0.0-10.0), and 'reason' (short string).\n"
        "Example:\n"
        '[{"index": 1, "score": 9.5, "reason": "Directly mentions the specific serial number"}, {"index": 2, "score": 2.0, "reason": "General discussion without specific data"}]\n'
        "Output ONLY valid raw JSON."
    )

    user_prompt = (
        f"User Query: {query}\n\n"
        f"Candidate Excerpts:\n{formatted_candidates}\n\n"
        f"Score all {len(chunks)} candidates now:"
    )

    for attempt in range(1, max_retries + 1):
        try:
            response = gemini_client.models.generate_content(
                model=settings.LLM_MODEL,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=rerank_system_instruction,
                    temperature=0.0,  # Deterministic scoring
                    response_mime_type="application/json",
                ),
            )

            response_text = response.text or "[]"
            parsed_scores: list[dict] = json.loads(response_text)

            # 2. Build index -> (score, reason) lookup map
            score_map: dict[int, tuple[float, str]] = {}
            for entry in parsed_scores:
                idx = entry.get("index")
                score = float(entry.get("score", 0.0))
                reason = str(entry.get("reason", ""))
                if isinstance(idx, int):
                    score_map[idx] = (score, reason)

            # 3. Attach scores to the original chunk dicts
            scored_chunks: list[dict] = []
            for idx, chunk in enumerate(chunks, start=1):
                chunk_copy = dict(chunk)
                score, reason = score_map.get(idx, (0.0, "Not scored by reranker"))
                chunk_copy["rerank_score"] = score
                chunk_copy["rerank_reason"] = reason
                scored_chunks.append(chunk_copy)

            # 4. Sort descending by rerank_score
            scored_chunks.sort(key=lambda x: x.get("rerank_score", 0.0), reverse=True)
            return scored_chunks[:top_k]

        except (APIError, json.JSONDecodeError, Exception) as e:
            if attempt >= max_retries:
                logger.warning(
                    f"Reranking failed after {max_retries} attempts ({e}). "
                    f"Falling back gracefully to Stage 1 RRF ranking order."
                )
                return chunks[:top_k]

            sleep_time = base_backoff_seconds * (2 ** (attempt - 1))
            logger.warning(
                f"Reranking attempt {attempt}/{max_retries} failed ({e}). "
                f"Retrying in {sleep_time:.1f}s..."
            )
            time.sleep(sleep_time)

    return chunks[:top_k]
