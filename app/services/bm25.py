import math
import re
from collections import Counter


class BM25:
    """
    Best Matching 25 (Okapi BM25) implementation.
    Standard information retrieval ranking function for keyword matching.
    """
    def __init__(self, corpus: list[dict], k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.corpus = corpus
        self.doc_count = len(corpus)

        self.doc_tokens: list[list[str]] = [self._tokenize(doc["text"]) for doc in corpus]
        self.doc_lengths: list[int] = [len(tokens) for tokens in self.doc_tokens]
        self.avg_doc_len = sum(self.doc_lengths) / self.doc_count if self.doc_count > 0 else 0

        # Term document frequencies
        self.df: dict[str, int] = Counter()
        for tokens in self.doc_tokens:
            for term in set(tokens):
                self.df[term] += 1

        # Inverse Document Frequency (IDF) precomputation
        self.idf: dict[str, float] = {}
        for term, freq in self.df.items():
            self.idf[term] = math.log(1.0 + (self.doc_count - freq + 0.5) / (freq + 0.5))

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        return re.findall(r"\w+", text.lower())

    def get_ranked_results(self, query: str, top_k: int = 10) -> list[dict]:
        query_terms = self._tokenize(query)
        if not query_terms or self.doc_count == 0:
            return []

        scored_docs: list[tuple[dict, float]] = []

        for idx, (doc, tokens) in enumerate(zip(self.corpus, self.doc_tokens)):
            doc_len = self.doc_lengths[idx]
            term_freqs = Counter(tokens)
            score = 0.0

            for term in query_terms:
                if term not in term_freqs:
                    continue
                tf = term_freqs[term]
                idf = self.idf.get(term, 0.0)
                # BM25 term weighting formula
                numerator = tf * (self.k1 + 1.0)
                denominator = tf + self.k1 * (1.0 - self.b + self.b * (doc_len / self.avg_doc_len))
                score += idf * (numerator / denominator)

            if score > 0.0:
                doc_copy = dict(doc)
                doc_copy["bm25_score"] = score
                scored_docs.append((doc_copy, score))

        scored_docs.sort(key=lambda x: x[1], reverse=True)
        return [doc for doc, _ in scored_docs[:top_k]]


def reciprocal_rank_fusion(
    vector_results: list[dict],
    bm25_results: list[dict],
    k: int = 60,
    top_k: int = 5,
) -> list[dict]:
    """
    Merges dense vector search results and sparse BM25 keyword search results
    using Reciprocal Rank Fusion (RRF):
    RRF_score(doc) = sum(1 / (k + rank_i))
    """
    scores: dict[str, float] = {}
    doc_map: dict[str, dict] = {}

    def get_chunk_key(doc: dict) -> str:
        if "id" in doc:
            return str(doc["id"])
        return f"{doc.get('filename')}_{doc.get('chunk_index', 0)}"

    # 1. Score vector results by rank
    for rank, doc in enumerate(vector_results, start=1):
        key = get_chunk_key(doc)
        scores[key] = scores.get(key, 0.0) + (1.0 / (k + rank))
        if key not in doc_map:
            doc_map[key] = doc

    # 2. Score BM25 results by rank
    for rank, doc in enumerate(bm25_results, start=1):
        key = get_chunk_key(doc)
        scores[key] = scores.get(key, 0.0) + (1.0 / (k + rank))
        if key not in doc_map:
            doc_map[key] = doc

    # 3. Sort by fused RRF score descending
    sorted_keys = sorted(scores.keys(), key=lambda x: scores[x], reverse=True)

    fused_results: list[dict] = []
    for key in sorted_keys[:top_k]:
        item = dict(doc_map[key])
        item["rrf_score"] = scores[key]
        fused_results.append(item)

    return fused_results
