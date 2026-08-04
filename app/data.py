"""Merchant data - served from an in-memory catalog.

Loaded from Supabase at startup (app/catalog.py); falls back to the offline SEED
if the DB is unreachable/empty. Conversation states only call the sync functions
here, which is what lets Dev 3's synchronous state machine stay unchanged.

The menu is normalised to numbered options routed by *intent*, so it works
whether the DB uses numeric keys or semantic keys ("price", "sizes", ...).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

try:
    from rapidfuzz.fuzz import ratio as _fuzz_ratio, partial_ratio as _fuzz_partial
except ImportError:  # pragma: no cover
    _fuzz_ratio = None
    _fuzz_partial = None

try:
    from sentence_transformers import SentenceTransformer
    import numpy as np
except ImportError:  # pragma: no cover
    SentenceTransformer = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]

_semantic_model: Any = None
_faq_embeddings: Any = None


@dataclass
class Product:
    name: str
    price: float
    sizes: list[str]
    stock: int
    description: str = ""
    url: str = ""          # product page on the Rezorra website
    image_url: str = ""    # direct link to the product photo (for WhatsApp Image Cards)
    id: str | None = None
    category: str = ""     # category name (e.g. "Kurtis") - used for matching/display
    colors: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    best_for: list[str] = field(default_factory=list)

    @property
    def product_url(self) -> str:
        """Compatibility alias for the database column name."""
        return self.url


@dataclass
class Faq:
    question: str
    answer: str
    keywords: list[str] = field(default_factory=list)


@dataclass
class MenuItem:
    number: str      # display number the user types, e.g. "1"
    label: str       # what the user sees, e.g. "Prices"
    intent: str      # canonical action: recommendation/delivery/order/faq/agent/category


# Canonical intents the state machine knows how to handle.
INTENTS = {"recommendation", "delivery", "order", "faq", "agent", "category"}

# Intents that used to exist (price/sizes/stock) are intentionally NOT mapped
# anymore - they must NOT collapse into `recommendation` just because the key
# contains "product".
_STALE_INTENTS = {
    "price", "prices", "stock", "sizes",
    "product_price", "product_sizes", "product_stock",
}


def canonical_intent(raw: str) -> str | None:
    """Map any DB option_key / target_intent to one canonical intent."""
    t = (raw or "").lower()
    if t in _STALE_INTENTS:
        return None
    # A category browse option (option_key/target_intent containing "category").
    if "category" in t or "categor" in t:
        return "category"
    # Product search is the primary feature - map all discovery-related words.
    if any(w in t for w in ("recommend", "search", "find", "browse", "clothes", "shop")):
        return "recommendation"
    if "deliver" in t or "cod" in t or "shipping" in t:
        return "delivery"
    if "order" in t or "buy" in t or "purchase" in t:
        return "order"
    if "faq" in t or "question" in t or "help" in t:
        return "faq"
    if "agent" in t or "human" in t or "support" in t or "talk" in t:
        return "agent"
    return None


@dataclass
class Catalog:
    products: list[Product] = field(default_factory=list)
    faqs: list[Faq] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    menu: list[MenuItem] = field(default_factory=list)
    escalation_keywords: list[str] = field(default_factory=list)
    source: str = "seed"


# --- Offline seed (fallback) ---

SEED = Catalog(
    products=[
        Product(
            "Floral Lawn Suit", 3850, ["S", "M", "L", "XL"], 45,
            "Premium 3-piece printed lawn suit with chiffon dupatta.",
            url="https://rezorra.com/products/floral-lawn-suit",
            id="seed-floral-lawn-suit", category="Lawn Suits",
            tags=["lawn", "printed", "3-piece"], best_for=["summer", "eid", "everyday"],
        ),
        Product(
            "Embroidered Kurti", 2490, ["S", "M", "L"], 20,
            "Elegant 1-piece cotton kurti with delicate embroidery.",
            url="https://rezorra.com/products/embroidered-kurti",
            id="seed-embroidered-kurti", category="Kurtis",
            tags=["embroidered", "cotton", "kurti"], best_for=["eid", "casual", "office"],
        ),
        Product(
            "Classic Cotton Trouser", 1450, ["S", "M", "L", "XL"], 60,
            "Slim-fit comfortable cotton trouser.",
            url="https://rezorra.com/products/classic-cotton-trouser",
            id="seed-classic-cotton-trouser", category="Trousers",
            tags=["cotton", "trouser", "pants"], best_for=["everyday", "office"],
        ),
        Product(
            "Silk Party Shirt", 4800, ["M", "L"], 5,
            "Luxurious pure silk printed shirt with hand-crafted embellishments.",
            url="https://rezorra.com/products/silk-party-shirt",
            id="seed-silk-party-shirt", category="Shirts",
            tags=["silk", "printed", "party"], best_for=["party", "formal", "wedding"],
        ),
    ],
    faqs=[
        Faq("What are your delivery charges?",
            "Delivery is Rs. 200 all across Pakistan. If your order value is above Rs. 3000, delivery is FREE!",
            ["delivery charge", "delivery fee", "shipping", "delivery cost", "free delivery", "delivery kitne"]),
        Faq("Do you support Cash on Delivery (COD)?",
            "Yes! We offer Cash on Delivery (COD) across Pakistan. You pay the rider in cash when your parcel arrives.",
            ["cod", "cash on delivery", "payment", "pay on delivery", "cod hoga", "cod available"]),
        Faq("How long does delivery take?",
            "We process orders within 24 hours. Delivery takes 2-4 working days for major cities and 3-5 days elsewhere.",
            ["delivery time", "how long", "delivery days", "delivery kab", "kitne din"]),
        Faq("What is your return and exchange policy?",
            "We have a 7-day return and exchange policy. Wrong size or a damaged item? Message us and we exchange it free. Tags must stay attached.",
            ["return", "exchange", "replace", "return policy", "size change", "wapis", "replacement"]),
        Faq("Where are you located? Do you have an outlet?",
            "We are an online-only brand based in Karachi and ship from our warehouse. No physical outlet.",
            ["location", "shop", "store", "outlet", "office", "address", "shop kahan"]),
    ],
    menu=[
        # Week 2: catalog replaced with semantic search
        MenuItem("1", "Search for Clothes", "recommendation"),
        MenuItem("2", "Browse by Category",  "category"),
        MenuItem("3", "Delivery & COD",     "delivery"),
        MenuItem("4", "Place an order",     "order"),
        MenuItem("5", "Ask a question",     "faq"),
        MenuItem("6", "Talk to a human",    "agent"),
    ],
    categories=["Lawn Suits", "Kurtis", "Trousers", "Shirts", "Party Wear"],
    escalation_keywords=[
        "agent", "human", "representative", "operator",
        "numainda", "banda", "bande", "insaan", "baat karao", "baat karni",
    ],
)

ACTIVE: Catalog = SEED


def set_active(catalog: Catalog) -> None:
    global ACTIVE, _faq_embeddings
    ACTIVE = catalog
    _faq_embeddings = None
    # Product search keeps its own derived index.  Import lazily to avoid a
    # module cycle (`product_search` reads the active catalog from this module).
    try:
        from app.product_search import invalidate_product_index
        invalidate_product_index()
    except ImportError:
        # Import-time callers and minimal tooling may not have the search module
        # available yet; the next search will build its index lazily.
        pass


# Preferred display order; anything unknown is appended after these.
MENU_ORDER = ["recommendation", "category", "delivery", "order", "faq", "agent"]

# Default labels used when the DB doesn't supply one (e.g. the injected FAQ option).
DEFAULT_LABELS = {
    "recommendation": "Search for Clothes",
    "category": "Browse by Category",
    "delivery": "Delivery & COD",
    "order": "Place an order",
    "faq": "Ask a question",
    "agent": "Talk to a human",
}


def build_menu(pairs: list[tuple[str, str]]) -> list[MenuItem]:
    """Turn (raw_key_or_intent, label) pairs into a clean, de-duplicated, ordered
    and numbered menu keyed by intent. Core flows (recommendation, category, faq)
    are always present even if an older DB menu has not been updated yet."""
    label_by_intent: dict[str, str] = {}
    for raw, label in pairs:
        intent = canonical_intent(raw) or canonical_intent(label)
        if intent and intent not in label_by_intent:
            label_by_intent[intent] = label.strip() or DEFAULT_LABELS.get(intent, intent.title())

    label_by_intent.setdefault("recommendation", DEFAULT_LABELS["recommendation"])
    label_by_intent.setdefault("category", DEFAULT_LABELS["category"])
    label_by_intent.setdefault("faq", DEFAULT_LABELS["faq"])

    ordered = sorted(label_by_intent, key=lambda i: MENU_ORDER.index(i) if i in MENU_ORDER else len(MENU_ORDER))
    return [MenuItem(str(n), label_by_intent[intent], intent) for n, intent in enumerate(ordered, 1)]


# --- Query functions the states call ---


def _normalize_text(text: str) -> str:
    """Lowercase and remove punctuation so matching is more forgiving."""
    return re.sub(r"[^\w\s]", " ", (text or "").lower()).strip()


def _similarity_ratio(a: str, b: str, partial: bool = False) -> float:
    """Return a 0-100 similarity score, with a RapidFuzz backend if installed.

    When *partial* is True (and RapidFuzz is available), use partial_ratio
    which finds the best matching substring — useful when comparing a long
    user query against a short keyword (e.g. "deilivery charges kitnay hain"
    vs "dilvery").
    """
    if not a or not b:
        return 0.0
    if _fuzz_ratio is not None and _fuzz_partial is not None:
        if partial:
            return _fuzz_partial(a, b)
        return _fuzz_ratio(a, b)
    return SequenceMatcher(None, a, b).ratio() * 100


def _semantic_available() -> bool:
    return SentenceTransformer is not None and np is not None


def _semantic_text_for_faq(faq: Faq) -> str:
    return f"{faq.question}. {' '.join(faq.keywords)}".strip()


def _load_semantic_model() -> Any:
    global _semantic_model
    if _semantic_model is not None:
        return _semantic_model
    if not _semantic_available():
        return None
    try:
        _semantic_model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
    except Exception:
        _semantic_model = None
    return _semantic_model


def _ensure_faq_embeddings() -> None:
    global _faq_embeddings
    if _faq_embeddings is not None or not _semantic_available():
        return
    model = _load_semantic_model()
    if model is None:
        return
    texts = [_semantic_text_for_faq(faq) for faq in ACTIVE.faqs]
    if not texts:
        _faq_embeddings = np.zeros((0, 0), dtype=np.float32)
        return
    _faq_embeddings = model.encode(texts, convert_to_numpy=True, normalize_embeddings=True)


def _semantic_match_faq(message: str) -> tuple[Faq | None, float]:
    if not _semantic_available() or not ACTIVE.faqs:
        return None, 0.0
    _ensure_faq_embeddings()
    if _faq_embeddings is None or _faq_embeddings.size == 0:
        return None, 0.0

    model = _load_semantic_model()
    if model is None:
        return None, 0.0

    query_embedding = model.encode(_normalize_query(message), convert_to_numpy=True, normalize_embeddings=True)
    scores = np.dot(_faq_embeddings, query_embedding)
    if scores.size == 0:
        return None, 0.0

    best_idx = int(np.argmax(scores))
    return ACTIVE.faqs[best_idx], float(scores[best_idx])


# --- Production FAQ matching ---

# Tunable thresholds — environment variables in production
FAQ_SEMANTIC_THRESHOLD = 0.30    # Cosine similarity for embedding match
FAQ_FUZZY_THRESHOLD = 75          # Composite score for fuzzy match (fallback)
FAQ_FUZZY_THRESHOLD_LONG = 70     # Lower threshold for queries >= 20 chars

# Roman Urdu spelling normalizer — data-driven, add variants here
_URDU_NORMALIZER = {
    "kitnay": "kitne", "kitna": "kitne", "kitny": "kitne",
    "hain": "hai", "he": "hai", "hy": "hai",
    "chahiay": "chahiye", "chahye": "chahiye",
    "deilivery": "delivery", "dilvery": "delivery", "dilivery": "delivery",
    "deliveri": "delivery",
    "mileyga": "milega",
    "lagengay": "lagenge", "lagingay": "lagenge",
    "kahan": "kaha", "kahaan": "kaha",
    "kabhi": "kab", "kub": "kab", "kb": "kab",
    "wapis": "wapas", "wapsi": "wapas",
    "chahiye": "chahiye", "chahie": "chahiye",
}


def _normalize_query(text: str) -> str:
    """Normalize a user query: lowercase, strip punctuation, normalize Roman Urdu."""
    text = re.sub(r"[^\w\s]", " ", (text or "").lower()).strip()
    tokens = text.split()
    normalized = []
    for t in tokens:
        t = _URDU_NORMALIZER.get(t, t)
        normalized.append(t)
    return " ".join(normalized)


def _fuzzy_composite(text: str) -> tuple[Faq | None, float]:
    """Per-FAQ composite score: question similarity + top-3 keywords + keyword density.

    No single signal dominates — the question anchors the topic (40%),
    top-3 keyword average prevents outlier hijacking (40%),
    and keyword density rewards breadth (20%).
    """
    best_faq: Faq | None = None
    best_score = 0.0
    for faq in ACTIVE.faqs:
        question = _normalize_text(faq.question)
        q_score = _similarity_ratio(text, question, partial=True)

        kw_scores = []
        for kw in faq.keywords:
            nkw = _normalize_text(kw)
            use_partial = len(text) > len(nkw) * 2
            kw_scores.append(_similarity_ratio(text, nkw, partial=use_partial))

        kw_scores.sort(reverse=True)
        kw_top3_avg = sum(kw_scores[:3]) / max(len(kw_scores[:3]), 1)
        kw_ratio = (sum(1 for s in kw_scores if s > 50) / max(len(kw_scores), 1)) * 100

        composite = q_score * 0.4 + kw_top3_avg * 0.4 + kw_ratio * 0.2
        if composite > best_score:
            best_score = composite
            best_faq = faq

    return best_faq, best_score


def match_faq(message: str) -> Faq | None:
    """Three-layer FAQ matching. Returns the best FAQ or None.

    Layer 1 — Exact match (highest priority)
        Question substring or exact keyword in query → instant return.
        No false positives because the keyword must appear verbatim.
        Single-word keywords are ambiguous and fall through to Layers 2/3.

    Layer 2 — Semantic embedding match (primary, context-aware)
        Cosine similarity on sentence-transformer embeddings.
        Handles Roman Urdu paraphrases and typos that keyword lists miss.
        Threshold: FAQ_SEMANTIC_THRESHOLD (default 0.30).
        Runs BEFORE fuzzy because it understands full-sentence context,
        preventing single common keywords (e.g. "order") from hijacking
        the match via partial-ratio in the fuzzy layer.

    Layer 3 — Fuzzy composite (high-confidence fallback)
        Per-FAQ composite of question similarity + top-3 keywords + density.
        Only reached when semantic confidence is below threshold.
        Threshold: FAQ_FUZZY_THRESHOLD (default 75).
    """
    text = _normalize_query(message)
    if not text:
        return None

    # --- Layer 1: Exact match ---
    # Collect all exact matches, then disambiguate.
    # Single-word generic keywords (e.g. "order") can match the wrong FAQ
    # ("order" in "kitne din lagenge order aane mein" hits "place order").
    # If multiple FAQs match or the only match is a single-word keyword,
    # fall through to embedding/fuzzy which do full-context matching.
    exact_matches = []
    for faq in ACTIVE.faqs:
        question = _normalize_text(faq.question)
        if question and question in text:
            return faq
        for kw in faq.keywords:
            if kw and _normalize_text(kw) in text:
                exact_matches.append((faq, kw))
                break

    if len(exact_matches) == 1:
        faq, kw = exact_matches[0]
        # Multi-word keywords are specific enough — return immediately
        if len(kw.split()) > 1:
            return faq
        # Single-word keyword is ambiguous — fall through
    elif len(exact_matches) > 1:
        # Multiple FAQs matched — ambiguous, fall through to embedding/fuzzy
        pass

    # --- Layer 2: Semantic embedding (primary) ---
    # Runs before fuzzy because it understands full-sentence context,
    # preventing single common keywords from hijacking the match.
    semantic_faq, semantic_score = _semantic_match_faq(message)
    if semantic_faq is not None and semantic_score >= FAQ_SEMANTIC_THRESHOLD:
        return semantic_faq

    # --- Layer 3: Fuzzy composite (high-confidence fallback) ---
    fuzzy_faq, fuzzy_score = _fuzzy_composite(text)
    if fuzzy_faq is not None:
        threshold = FAQ_FUZZY_THRESHOLD_LONG if len(text) >= 20 else FAQ_FUZZY_THRESHOLD
        if fuzzy_score >= threshold:
            return fuzzy_faq

    return None


def match_faq_exact(message: str) -> Faq | None:
    """Exact keyword/question match only — no fuzzy, no semantic.

    Used by the escalation guard so that "return policy" (which contains the
    escalation keyword "return") is answered as a FAQ, while "I want to talk
    to a human" (no FAQ keyword) still triggers handoff.
    """
    text = _normalize_text(message)
    if not text:
        return None
    for faq in ACTIVE.faqs:
        question = _normalize_text(faq.question)
        if question and question in text:
            return faq
        for kw in faq.keywords:
            if kw and _normalize_text(kw) in text:
                return faq
    return None


def search_products(
    query: str, offset: int = 0, limit: int = 3, category: str | None = None
) -> list[Product]:
    """Return a page of Dev 2's ranked semantic/fuzzy product matches.

    The list-returning interface is the shared Dev2/Dev4 contract.  Ranking,
    Roman-Urdu normalization, cosine similarity and thresholding live in
    ``app.product_search``; this facade unwraps ``ProductMatch`` objects for
    the conversation flow.  A one-item page is allowed internally so callers
    can cheaply determine whether a Show More page exists.

    ``category`` restricts the search to products whose category name matches
    (case-insensitive) — used by the "Browse by Category" flow.
    """
    if not ACTIVE.products or limit <= 0 or offset < 0:
        return []
    # An empty query is only valid with an explicit category filter (category
    # browsing lists a whole category).  Otherwise there is nothing to rank.
    if not query and not category:
        return []
    from app.product_search import search_products as ranked_search

    ranked_page = ranked_search(
        query,
        offset=offset,
        # The ranked API enforces user-facing page sizes of 3-5. Dev4 uses
        # limit=1 only as a look-ahead probe, so fetch 3 and unwrap one.
        limit=max(3, min(5, limit)),
        category=category,
    )
    return [match.product for match in ranked_page.results[:limit]]


def search_page(
    query: str, offset: int = 0, limit: int = 3, category: str | None = None
) -> Any:
    """Like :func:`search_products` but returns the full ranked ``SearchPage``
    so callers can read ``total_matches`` / ``next_offset`` / ``has_more``."""
    if not ACTIVE.products or limit <= 0 or offset < 0:
        from app.product_search import SearchPage
        return SearchPage(
            query=query or "", normalized_query="", no_match=not query and not category
        )
    if not query and not category:
        from app.product_search import SearchPage
        return SearchPage(
            query=query or "", normalized_query="", no_match=True
        )
    from app.product_search import search_products as ranked_search
    return ranked_search(
        query,
        offset=offset,
        limit=max(3, min(5, limit)),
        category=category,
    )


def is_escalation(message: str) -> bool:
    text = message.lower()
    return any(kw and kw in text for kw in ACTIVE.escalation_keywords)


def menu_item_for(number: str) -> MenuItem | None:
    # Accept "1", " 1 ", "1.", "1)", "(1)" - i.e. a bare number with surrounding
    # punctuation - but NOT "option 1" or "I want 1 shirt".
    m = re.fullmatch(r"\W*(\d{1,3})\W*", number.strip())
    key = m.group(1) if m else number.strip()
    for item in ACTIVE.menu:
        if item.number == key:
            return item
    return None


def menu_intent_for(text: str) -> MenuItem | None:
    """Match a menu item by its canonical intent string.

    This is what comes back when the user taps a native list row: the row's
    `id` is set to the intent (e.g. "price"), so we route on it directly
    instead of requiring a typed number.
    """
    t = (text or "").strip().lower()
    for item in ACTIVE.menu:
        if item.intent == t:
            return item
    return None


def delivery_answer() -> str:
    wanted = ("delivery", "cod", "cash on delivery")
    parts = [f.answer for f in ACTIVE.faqs
             if any(w in (f.question + " " + " ".join(f.keywords)).lower() for w in wanted)]
    return "\n".join(parts) if parts else "Please ask us about delivery and we'll help."


# --- Formatting helpers ---

def format_main_menu(header: str = "") -> str:
    lines = [header] if header else []
    lines.append("How can we help you today? Reply with a number:")
    lines += [f"{m.number}. {m.label}" for m in ACTIVE.menu]
    return "\n".join(lines)


def format_prices() -> str:
    lines = ["*Our prices:*"]
    lines += [f"- {p.name}: Rs. {int(p.price)}" for p in ACTIVE.products]
    return "\n".join(lines)


def format_sizes() -> str:
    lines = ["*Available sizes:*"]
    lines += [f"- {p.name}: {', '.join(p.sizes) if p.sizes else 'N/A'}" for p in ACTIVE.products]
    return "\n".join(lines)


def format_stock() -> str:
    lines = ["*In stock right now:*"]
    for p in ACTIVE.products:
        tag = "Low stock!" if p.stock <= 10 else "In stock"
        lines.append(f"- {p.name}: {p.stock} units ({tag})")
    return "\n".join(lines)


def format_recommendation() -> str:
    lines = ["*Popular picks:*"]
    for p in sorted(ACTIVE.products, key=lambda x: x.stock, reverse=True)[:3]:
        lines.append(f"- {p.name}: Rs. {int(p.price)} ({', '.join(p.sizes) if p.sizes else 'N/A'})")
    return "\n".join(lines)
