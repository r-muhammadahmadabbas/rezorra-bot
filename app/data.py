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


@dataclass
class Faq:
    question: str
    answer: str
    keywords: list[str] = field(default_factory=list)


@dataclass
class MenuItem:
    number: str      # display number the user types, e.g. "1"
    label: str       # what the user sees, e.g. "Prices"
    intent: str      # canonical action: price/sizes/stock/delivery/order/recommendation/faq/agent


# Canonical intents the state machine knows how to handle.
INTENTS = {"price", "sizes", "stock", "delivery", "order", "recommendation", "faq", "agent"}


def canonical_intent(raw: str) -> str | None:
    """Map any DB option_key / target_intent to one canonical intent."""
    t = (raw or "").lower()
    if "recommend" in t:
        return "recommendation"
    if "price" in t:
        return "price"
    if "size" in t:
        return "sizes"
    if "stock" in t:
        return "stock"
    if "deliver" in t:
        return "delivery"
    if "order" in t or "buy" in t or "purchase" in t:
        return "order"
    if "faq" in t or "question" in t:
        return "faq"
    if "agent" in t or "human" in t or "support" in t:
        return "agent"
    return None


@dataclass
class Catalog:
    products: list[Product] = field(default_factory=list)
    faqs: list[Faq] = field(default_factory=list)
    menu: list[MenuItem] = field(default_factory=list)
    escalation_keywords: list[str] = field(default_factory=list)
    source: str = "seed"


# --- Offline seed (fallback) ---

SEED = Catalog(
    products=[
        Product("Floral Lawn Suit", 3850, ["S", "M", "L", "XL"], 45,
                "Premium 3-piece printed lawn suit with chiffon dupatta."),
        Product("Embroidered Kurti", 2490, ["S", "M", "L"], 20,
                "Elegant 1-piece cotton kurti with delicate embroidery."),
        Product("Classic Cotton Trouser", 1450, ["S", "M", "L", "XL"], 60,
                "Slim-fit comfortable cotton trouser."),
        Product("Silk Party Shirt", 4800, ["M", "L"], 5,
                "Luxurious pure silk printed shirt with hand-crafted embellishments."),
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
        MenuItem("1", "Prices", "price"),
        MenuItem("2", "Sizes & fit", "sizes"),
        MenuItem("3", "Stock availability", "stock"),
        MenuItem("4", "Delivery & COD", "delivery"),
        MenuItem("5", "Place an order", "order"),
        MenuItem("6", "Ask a question (FAQ)", "faq"),
        MenuItem("7", "Talk to a human agent", "agent"),
    ],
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


# Preferred display order; anything unknown is appended after these.
MENU_ORDER = ["price", "sizes", "stock", "delivery", "recommendation", "order", "faq", "agent"]

# Default labels used when the DB doesn't supply one (e.g. the injected FAQ option).
DEFAULT_LABELS = {
    "price": "Prices", "sizes": "Sizes & fit", "stock": "Stock availability",
    "delivery": "Delivery & COD", "recommendation": "Product recommendation",
    "order": "Place an order", "faq": "Ask a question (FAQ)", "agent": "Talk to a human agent",
}


def build_menu(pairs: list[tuple[str, str]]) -> list[MenuItem]:
    """Turn (raw_key_or_intent, label) pairs into a clean, de-duplicated, ordered
    and numbered menu keyed by intent. Always includes an FAQ option."""
    label_by_intent: dict[str, str] = {}
    for raw, label in pairs:
        intent = canonical_intent(raw) or canonical_intent(label)
        if intent and intent not in label_by_intent:
            label_by_intent[intent] = label.strip() or DEFAULT_LABELS.get(intent, intent.title())

    # Guarantee an FAQ entry even if the DB has none.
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

    query_embedding = model.encode(_normalize_text(message), convert_to_numpy=True, normalize_embeddings=True)
    scores = np.dot(_faq_embeddings, query_embedding)
    if scores.size == 0:
        return None, 0.0

    best_idx = int(np.argmax(scores))
    return ACTIVE.faqs[best_idx], float(scores[best_idx])


_DELIVERY_TIME_WORDS = {"din", "days", "time", "kab", "kitne", "lagenge",
                         "arrive", "milega", "when", "long", "take"}


def match_faq(message: str) -> Faq | None:
    text = _normalize_text(message)
    if not text:
        return None

    # Exact keyword / question membership is the strongest signal, but we need
    # context awareness: a generic keyword like "order" in "kitne din order
    # aane mein" should NOT beat a delivery-time FAQ.  So we collect all exact
    # keyword matches first, then apply a disambiguation pass.
    exact_faqs: list[tuple[Faq, str]] = []          # (faq, matched_keyword)
    for faq in ACTIVE.faqs:
        question = _normalize_text(faq.question)
        if question and question in text:
            return faq                               # full question = instant win
        for kw in faq.keywords:
            if kw and _normalize_text(kw) in text:
                exact_faqs.append((faq, kw))
                break                                # one keyword per FAQ is enough

    if exact_faqs:
        # Disambiguation: if the query contains delivery-time context words,
        # demote any FAQ whose only match was a generic single-word keyword
        # like "order".  This lets "kitne din lagenge order aane mein" fall
        # through to fuzzy/semantic instead of hitting the "place order" FAQ.
        has_time_context = any(w in text for w in _DELIVERY_TIME_WORDS)
        if has_time_context and len(exact_faqs) == 1:
            faq, kw = exact_faqs[0]
            if len(kw.split()) == 1:
                pass  # skip single-word generic keyword — fall through
            else:
                return faq  # multi-word keyword is specific enough
        elif len(exact_faqs) == 1:
            return exact_faqs[0][0]
        elif len(exact_faqs) > 1:
            # Multiple FAQs matched — prefer the one whose keywords overlap most
            best_faq, best_kw = exact_faqs[0]
            best_score = 0
            for faq, kw in exact_faqs:
                kw_count = sum(1 for k in faq.keywords
                               if k and _normalize_text(k) in text)
                score = kw_count
                if len(kw.split()) == 1 and has_time_context:
                    score -= 2
                if score > best_score:
                    best_score, best_faq, best_kw = score, faq, kw
            if best_score > 0:
                return best_faq

    # Fuzzy-match the incoming query against FAQs and their keywords.
    # For long queries, use partial matching against short keywords so that
    # "deilivery charges kitnay hain" still matches "dilvery".
    best_faq: Faq | None = None
    best_score = 0.0
    for faq in ACTIVE.faqs:
        question = _normalize_text(faq.question)
        best_score_for_faq = _similarity_ratio(text, question, partial=True)
        if best_score_for_faq > best_score:
            best_score, best_faq = best_score_for_faq, faq

        for kw in faq.keywords:
            nkw = _normalize_text(kw)
            # Use partial matching when query is significantly longer than keyword
            use_partial = len(text) > len(nkw) * 2
            score = _similarity_ratio(text, nkw, partial=use_partial)
            if score > best_score:
                best_score, best_faq = score, faq

    if best_score >= 85:
        return best_faq
    if best_score >= 75 and len(text) >= 20:
        return best_faq

    semantic_faq, semantic_score = _semantic_match_faq(message)
    if semantic_faq is not None and semantic_score >= 0.72:
        return semantic_faq
    if semantic_faq is not None and semantic_score >= 0.65 and len(text) >= 20:
        return semantic_faq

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
    lines.append("\nType a number for something else, or MENU for the options.")
    return "\n".join(lines)


def format_sizes() -> str:
    lines = ["*Available sizes:*"]
    lines += [f"- {p.name}: {', '.join(p.sizes) if p.sizes else 'N/A'}" for p in ACTIVE.products]
    lines.append("\nType MENU for the options.")
    return "\n".join(lines)


def format_stock() -> str:
    lines = ["*In stock right now:*"]
    for p in ACTIVE.products:
        tag = "Low stock!" if p.stock <= 10 else "In stock"
        lines.append(f"- {p.name}: {p.stock} units ({tag})")
    lines.append("\nType MENU for the options.")
    return "\n".join(lines)


def format_recommendation() -> str:
    lines = ["*Popular picks:*"]
    for p in sorted(ACTIVE.products, key=lambda x: x.stock, reverse=True)[:3]:
        lines.append(f"- {p.name}: Rs. {int(p.price)} ({', '.join(p.sizes) if p.sizes else 'N/A'})")
    lines.append("\nType MENU for the options.")
    return "\n".join(lines)
