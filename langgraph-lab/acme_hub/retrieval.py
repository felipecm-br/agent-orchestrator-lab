"""Retrieval Híbrido (BM25 + Dense Vector + RRF) com Pre-Filtering obrigatório ANTES do Top-K.

Garante:
  1. Isolamento estrito (tenant_id + allowed_domains + owner_id) ANTES de qualquer score;
  2. BM25 lexical preciso para códigos exatos (ERR-104, RATE-429, CONT-2026-88);
  3. Busca vetorial densa via EmbeddingPort (LocalHashEmbedder ou Amazon Titan v2);
  4. Fusão por RRF (Reciprocal Rank Fusion, k=60) sem conflito de escalas.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from typing import Any

from acme_hub.ports import EmbeddingPort

TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def _tokenize(text: str) -> list[str]:
    lower = text.lower()
    compound = TOKEN_RE.findall(lower)
    # Inclui tanto termos compostos (err-104, cont-2026-88) quanto subtokens
    parts = re.findall(r"[a-z0-9]+", lower)
    return [tok for tok in (*compound, *parts) if len(tok) > 1]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class LocalHashEmbedder:
    """Embedder vetorial determinístico (feature hashing n-grams) para modo local/CI (0 custo)."""

    def __init__(self, dimensions: int = 128) -> None:
        self.dimensions = dimensions

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = _tokenize(text)
        features: list[str] = list(tokens)
        # Adiciona trigramas de caracteres para capturar proximidade lexical/semântica leve
        for tok in tokens:
            if len(tok) >= 4:
                for i in range(len(tok) - 2):
                    features.append(f"3g:{tok[i : i + 3]}")

        for feat in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign

        norm = math.sqrt(sum(v * v for v in vec))
        return [v / norm for v in vec] if norm > 0 else vec


class HybridRetriever:
    """Motor de busca híbrida (BM25 + Dense Vector + RRF) com Pre-Filter de segurança."""

    def __init__(
        self,
        documents: list[dict[str, Any]],
        embedder: EmbeddingPort | None = None,
        *,
        rrf_k: int = 60,
        min_lexical_or_semantic: float = 0.05,
    ) -> None:
        self.documents = documents
        self.embedder: EmbeddingPort = embedder or LocalHashEmbedder()
        self.rrf_k = rrf_k
        self.min_lexical_or_semantic = min_lexical_or_semantic
        self._doc_vectors: dict[str, list[float]] = {}

    def _get_doc_vector(self, doc: dict[str, Any]) -> list[float]:
        doc_id = str(doc["id"])
        if doc_id not in self._doc_vectors:
            if "embedding" in doc and doc["embedding"]:
                self._doc_vectors[doc_id] = [float(x) for x in doc["embedding"]]
            else:
                self._doc_vectors[doc_id] = self.embedder.embed(
                    f"{doc['title']} {doc['content']}"
                )
        return self._doc_vectors[doc_id]

    def _bm25_scores(
        self,
        query_tokens: list[str],
        corpus: list[dict[str, Any]],
        k1: float = 1.5,
        b: float = 0.75,
    ) -> dict[str, float]:
        if not corpus or not query_tokens:
            return {}
        tokenized_docs = {
            str(d["id"]): _tokenize(f"{d['title']} {d['content']}") for d in corpus
        }
        avg_dl = sum(len(toks) for toks in tokenized_docs.values()) / len(corpus)
        n_docs = len(corpus)

        df: Counter[str] = Counter()
        for toks in tokenized_docs.values():
            for tok in set(toks):
                df[tok] += 1

        scores: dict[str, float] = {}
        for doc_id, toks in tokenized_docs.items():
            tf = Counter(toks)
            dl = len(toks) or 1
            score = 0.0
            for q in query_tokens:
                if q not in tf:
                    continue
                idf = math.log(1.0 + (n_docs - df[q] + 0.5) / (df[q] + 0.5))
                freq = tf[q]
                denom = freq + k1 * (1.0 - b + b * (dl / max(avg_dl, 1.0)))
                score += idf * ((freq * (k1 + 1.0)) / denom)
            scores[doc_id] = score
        return scores

    def search(
        self,
        *,
        query: str,
        tenant_id: str,
        user_id: str,
        allowed_domains: list[str],
        top_k: int = 2,
    ) -> list[dict[str, Any]]:
        """Aplica Pre-Filter (tenant_id + allowed_domains + owner_id) ANTES do BM25+Vetor+RRF."""
        safe_universe = [
            doc
            for doc in self.documents
            if doc["tenant_id"] == tenant_id
            and doc["domain"] in allowed_domains
            and (doc["owner_id"] is None or doc["owner_id"] == user_id)
        ]
        if not safe_universe:
            return []

        q_tokens = _tokenize(query)
        bm25 = self._bm25_scores(q_tokens, safe_universe)

        q_vec = self.embedder.embed(query)
        dense = {
            str(doc["id"]): cosine_similarity(q_vec, self._get_doc_vector(doc))
            for doc in safe_universe
        }

        # Rankings separados (somente docs com algum sinal positivo)
        bm25_ranked = [
            doc_id
            for doc_id, s in sorted(bm25.items(), key=lambda x: x[1], reverse=True)
            if s > 0.0
        ]
        dense_ranked = [
            doc_id
            for doc_id, s in sorted(dense.items(), key=lambda x: x[1], reverse=True)
            if s >= self.min_lexical_or_semantic
        ]

        rrf_scores: dict[str, float] = {}
        for rank, doc_id in enumerate(bm25_ranked, start=1):
            rrf_scores[doc_id] = rrf_scores.get(doc_id, 0.0) + 1.0 / (self.rrf_k + rank)
        for rank, doc_id in enumerate(dense_ranked, start=1):
            rrf_scores[doc_id] = rrf_scores.get(doc_id, 0.0) + 1.0 / (self.rrf_k + rank)

        docs_by_id = {str(d["id"]): d for d in safe_universe}
        ordered_ids = sorted(
            rrf_scores.keys(),
            key=lambda doc_id: (rrf_scores[doc_id], bm25.get(doc_id, 0.0), dense.get(doc_id, 0.0)),
            reverse=True,
        )

        results: list[dict[str, Any]] = []
        for doc_id in ordered_ids[:top_k]:
            doc_copy = dict(docs_by_id[doc_id])
            doc_copy["retrieval_scores"] = {
                "bm25": round(bm25.get(doc_id, 0.0), 4),
                "dense": round(dense.get(doc_id, 0.0), 4),
                "rrf": round(rrf_scores[doc_id], 6),
            }
            results.append(doc_copy)
        return results
