"""Ranked product discovery over the active merchant catalog.

The webhook/state-machine path is synchronous, so this module searches the
catalog already loaded by :mod:`app.catalog`.  Supabase remains the source of
truth; refreshing the catalog invalidates this derived index.  Semantic
embeddings are optional and lazy.  A deterministic lexical/fuzzy scorer keeps
the bot usable with the offline seed and when the embedding model is not
installed or cannot be loaded.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Iterable

from app import data

try:
    from rapidfuzz.fuzz import partial_ratio, ratio
except ImportError:  # pragma: no cover - exercised by minimal deployments
    partial_ratio = None
    ratio = None

try:
    import numpy as np
except ImportError:  # pragma: no cover - exercised by minimal deployments
    np = None

try:
    from sentence_transformers import SentenceTransformer
except ImportError:  # pragma: no cover - exercised by minimal deployments
    SentenceTransformer = None  # type: ignore[assignment]


DEFAULT_PAGE_SIZE = 5
MIN_PAGE_SIZE = 3
MAX_PAGE_SIZE = 5
# Scores are in [0, 1].  Raised high when the catalog was small, the threshold
# was 0.38 which is too tight for messy Roman-Urdu/typo queries whose cosine
# similarity lands in the 0.30-0.38 band. 0.30 keeps the (now token-gated)
# lexical false positives out while letting genuine paraphrases through.
PRODUCT_MIN_SCORE = float(os.getenv("REZORRA_PRODUCT_MIN_SCORE", "0.30"))

_STOP_WORDS = {
    "a", "an", "and", "chahiye", "do", "for", "hai", "hain", "i", "in",
    "ka", "ke", "ki", "k", "mujhe", "please", "the", "to", "want", "with",
    "mein", "me", "pe", "par", "wala", "wali", "waali", "waly",
}

_ROMAN_URDU_NORMALIZER = {
    "kitnay": "kitne", "kitna": "kitne", "kitny": "kitne",
    "hain": "hai", "hy": "hai", "he": "hai",
    "chahiay": "chahiye", "chahye": "chahiye", "chahie": "chahiye",
    "deilivery": "delivery", "dilvery": "delivery", "dilivery": "delivery",
    "deliveri": "delivery", "wapis": "wapas", "wapsi": "wapas",
    "kahan": "kaha", "kahaan": "kaha",
    "pehnay": "pehenay", "pehnai": "pehenay", "pehnne": "pehenay",
}

# Everyday-clothing synonyms so basic searches match the catalog regardless
# of the seller's wording (e.g. "pant"/"pants" -> "trouser" so the "Trousers"
# products surface, "tee"/"tshirt" -> "shirt"). Applied to both the query and
# the product text by normalize_query(), keeping the match symmetric.
_CLOTHING_SYNONYMS = {
    "pant": "trouser", "pants": "trouser", "trousers": "trouser",
    "tshirt": "shirt", "t-shirt": "shirt", "tee": "shirt",
    "kurtas": "kurta", "kurta": "kurta",
}


@dataclass
class ProductMatch:
    """One ranked product and its normalized relevance score."""

    product: data.Product
    score: float
    lexical_score: float = 0.0
    semantic_score: float | None = None


@dataclass
class SearchPage:
    """A bounded, deterministic page of ranked product matches."""

    query: str
    normalized_query: str
    results: list[ProductMatch] = field(default_factory=list)
    offset: int = 0
    limit: int = DEFAULT_PAGE_SIZE
    total_matches: int = 0
    next_offset: int | None = None
    no_match: bool = False

    @property
    def has_more(self) -> bool:
        return self.next_offset is not None


@dataclass
class _ProductRecord:
    product: data.Product
    searchable_text: str
    tokens: set[str]
    name_text: str
    name_tokens: set[str]


def normalize_query(value: str) -> str:
    """Normalize punctuation, casing, common Roman-Urdu variants and stopwords."""
    text = re.sub(r"[^\w\s]", " ", str(value or "").lower())
    tokens = []
    for token in text.split():
        token = _ROMAN_URDU_NORMALIZER.get(token, token)
        token = _CLOTHING_SYNONYMS.get(token, token)
        if token and token not in _STOP_WORDS:
            tokens.append(token)
    return " ".join(tokens)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        return " ".join(_text(item) for item in value)
    return str(value)


def _similarity(left: str, right: str, *, partial: bool = False) -> float:
    if not left or not right:
        return 0.0
    if ratio is not None and partial_ratio is not None:
        value = partial_ratio(left, right) if partial else ratio(left, right)
        return float(value) / 100.0
    return SequenceMatcher(None, left, right).ratio()


def _record_for(product: data.Product) -> _ProductRecord:
    name = normalize_query(product.name)
    fields = [
        product.name,
        product.category,
        product.description,
        product.sizes,
        product.colors,
        product.tags,
        product.best_for,
    ]
    searchable = normalize_query(" ".join(_text(value) for value in fields))
    return _ProductRecord(
        product=product,
        searchable_text=searchable,
        tokens=set(searchable.split()),
        name_text=name,
        name_tokens=set(name.split()),
    )


class ProductSearchIndex:
    """Immutable product records plus a lazily-created semantic matrix."""

    def __init__(
        self,
        products: Iterable[data.Product],
        semantic_model: Any = None,
        *,
        enable_semantic: bool = True,
    ):
        self._records = tuple(_record_for(product) for product in products)
        self._semantic_model = semantic_model
        self._semantic_attempted = not enable_semantic
        self._embeddings: Any = None

    @property
    def products(self) -> tuple[data.Product, ...]:
        return tuple(record.product for record in self._records)

    def _ensure_embeddings(self) -> None:
        if self._semantic_attempted:
            return
        self._semantic_attempted = True
        if np is None or not self._records:
            return
        try:
            if self._semantic_model is None:
                if SentenceTransformer is None:
                    return
                self._semantic_model = SentenceTransformer(
                    "sentence-transformers/all-MiniLM-L6-v2"
                )
            self._embeddings = self._semantic_model.encode(
                [record.searchable_text for record in self._records],
                convert_to_numpy=True,
                normalize_embeddings=True,
            )
        except Exception:
            # Search must continue with fuzzy matching when the optional model
            # is unavailable, cannot download, or has a runtime incompatibility.
            self._semantic_model = None
            self._embeddings = None

    def _semantic_scores(self, query: str) -> list[float | None]:
        self._ensure_embeddings()
        if self._semantic_model is None or self._embeddings is None or np is None:
            return [None] * len(self._records)
        try:
            query_embedding = self._semantic_model.encode(
                query, convert_to_numpy=True, normalize_embeddings=True
            )
            scores = np.dot(self._embeddings, query_embedding)
            # Sentence-transformer cosine values are normally [0, 1] for this
            # model. Clamp defensively so callers always receive [0, 1].
            return [max(0.0, min(1.0, float(score))) for score in scores]
        except Exception:
            return [None] * len(self._records)

    @staticmethod
    def _token_overlap(query_tokens: set[str], product_tokens: set[str]) -> float:
        """Fraction of query tokens that match a product token by substring.

        A query token matches if it is a substring of, or contains, a product
        token. This handles inflections ("shirts" <-> "shirt") and Roman-Urdu
        spellings while rejecting accidental substring coincidences such as
        "pants" against "pastel"/"party" (no token relationship -> no match).
        """
        if not query_tokens:
            return 0.0
        matched = 0
        for q in query_tokens:
            if len(q) < 2:
                continue
            for p in product_tokens:
                if len(p) < 2:
                    continue
                if q in p or p in q:
                    matched += 1
                    break
        return matched / len(query_tokens)

    @staticmethod
    def _lexical_score(query: str, record: _ProductRecord) -> float:
        query_tokens = set(query.split())
        if not query_tokens:
            return 0.0

        name_overlap = ProductSearchIndex._token_overlap(query_tokens, record.name_tokens)
        field_overlap = ProductSearchIndex._token_overlap(query_tokens, record.tokens)
        # Fuzzy substring similarity is noisy for short queries (e.g. "pants"
        # substring-matches "pastel"), so only apply it when the query and the
        # field actually share a token. Otherwise unrelated items get a phantom
        # lexical score and surface above the threshold.
        name_similarity = _similarity(query, record.name_text, partial=True) if name_overlap else 0.0
        field_similarity = _similarity(query, record.searchable_text, partial=True) if field_overlap else 0.0

        # Name and explicit metadata are stronger evidence than a broad
        # description.  Exact phrases receive a full score.
        if query in record.name_text:
            return 1.0
        score = max(
            0.55 * name_overlap + 0.25 * field_overlap + 0.20 * name_similarity,
            0.45 * field_overlap + 0.35 * name_similarity + 0.20 * field_similarity,
        )
        return max(0.0, min(1.0, score))

    def search(
        self,
        query: str,
        *,
        offset: int = 0,
        limit: int = DEFAULT_PAGE_SIZE,
        min_score: float = PRODUCT_MIN_SCORE,
        category: str | None = None,
    ) -> SearchPage:
        if offset < 0:
            raise ValueError("offset must be non-negative")
        if not MIN_PAGE_SIZE <= limit <= MAX_PAGE_SIZE:
            raise ValueError(f"limit must be between {MIN_PAGE_SIZE} and {MAX_PAGE_SIZE}")
        if not 0.0 <= min_score <= 1.0:
            raise ValueError("min_score must be between 0 and 1")

        normalized = normalize_query(query)
        want_category = (category or "").strip().lower()
        page = SearchPage(
            query=str(query or ""), normalized_query=normalized,
            offset=offset, limit=limit,
        )
        # An empty query is only meaningful with a category filter: browsing a
        # whole category lists every matching product. Without either, no match.
        if not normalized and not want_category:
            page.no_match = offset == 0
            return page

        # Scope the candidate records to the requested category when given.
        if want_category:
            records = [
                r for r in self._records
                if (r.product.category or "").lower() == want_category
            ]
        else:
            records = list(self._records)

        semantic_scores = self._semantic_scores(normalized)
        # Map each filtered record back to its semantic score via the full index.
        # _semantic_scores returns one score per record in self._records order,
        # so look it up by the record's position in the full collection.
        by_identity = {id(r): i for i, r in enumerate(self._records)}
        ranked: list[tuple[int, ProductMatch]] = []
        for seq, record in enumerate(records):
            idx = by_identity[id(record)]
            lexical = self._lexical_score(normalized, record)
            semantic = semantic_scores[idx]
            if semantic is None:
                score = lexical
            else:
                # Preserve strong lexical intent while allowing a semantic
                # paraphrase to surface a product with little token overlap.
                score = max(lexical, 0.65 * semantic + 0.35 * lexical)
            # When only a category was requested (no free text), surface every
            # product in that category above the threshold.
            if not normalized:
                score = max(score, 0.6)
            if score >= min_score:
                ranked.append((seq, ProductMatch(record.product, score, lexical, semantic)))

        ranked.sort(key=lambda item: (-item[1].score, item[0]))
        page.total_matches = len(ranked)
        selected = ranked[offset:offset + limit]
        page.results = [match for _, match in selected]
        if offset + len(page.results) < page.total_matches:
            page.next_offset = offset + len(page.results)
        page.no_match = not ranked and offset == 0
        return page


_active_index: ProductSearchIndex | None = None


def invalidate_product_index() -> None:
    """Discard the index after a catalog refresh."""
    global _active_index
    _active_index = None


def get_product_index() -> ProductSearchIndex:
    global _active_index
    if _active_index is None:
        _active_index = ProductSearchIndex(data.ACTIVE.products)
    return _active_index


def search_products(
    query: str,
    *,
    offset: int = 0,
    limit: int = DEFAULT_PAGE_SIZE,
    min_score: float = PRODUCT_MIN_SCORE,
    category: str | None = None,
) -> SearchPage:
    """Search the active DB/seed catalog and return one bounded result page."""
    return get_product_index().search(
        query, offset=offset, limit=limit, min_score=min_score, category=category
    )

