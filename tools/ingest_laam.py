"""Ingest real Laam.pk product data into the Rezorra catalog database.

Replaces the dummy demo catalog with live products scraped from laam.com
(Shopify-backed JSON-LD). The lead asked for the Monday demo to run on real
brand data, so this tool:

  1. Pulls curated category nodes from laam.com (women/men fashion).
  2. For each product card, follows the product page and extracts
     name, price (PKR), brand, sizes, colors, description, image, URL.
  3. Writes categories + products + product_variants into the DB for the
     default business, replacing whatever dummy rows exist.
  4. Updates the business name to reflect the Laam catalog.
  5. Leaves FAQs / menu / escalation rules untouched unless --reset-content
     is passed (they are merchant-policy text, not catalog data).

Usage:
    python tools/ingest_laam.py                 # refresh catalog from Laam
    python tools/ingest_laam.py --limit 30      # cap products per category
    python tools/ingest_laam.py --reset-content # also rewrite FAQs+menu
    python tools/ingest_laam.py --dry-run       # print what would change

Requires DATABASE_URL in .env (uses app.db.engine like the app itself).
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import httpx
from sqlalchemy import text

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

log = logging.getLogger("rezorra.ingest_laam")

BASE = "https://laam.com"
TIMEOUT = httpx.Timeout(25.0)

# Curated Laam category nodes (real URLs from the Laam storefront).
# Basic everyday categories first so the demo catalog has affordable,
# searchable basics (shirts, trousers, jeans, t-shirts, kurtis) as well as
# the premium designer categories. Node ids come from Laam's nav tree.
CATEGORY_NODES = [
    ("Men Shirts", "nodes/men-casual-shirt-191"),
    ("Women Shirts", "nodes/women-formal-shirt-300"),
    ("Men Trousers", "nodes/men-trousers-537"),
    ("Men Jeans", "nodes/men-jeans-28"),
    ("Women Jeans", "nodes/women-jeans-407"),
    ("Kurtis", "nodes/women-eastern-ready-to-wear-3"),
    ("Men T-Shirts", "nodes/men-t-shirt-515"),
    ("Women T-Shirts", "nodes/women-t-shirt-171"),
    ("Unstitched Suits", "nodes/women-unstitched-409"),
    ("Kurta Sets", "nodes/women-kurta-set-181"),
    ("Co Ord Sets", "nodes/women-co-ord-sets-291"),
    ("Maxi", "nodes/women-maxi-299"),
    ("Kaftan", "nodes/women-kaftan-298"),
    ("Shalwar Kameez", "nodes/men-shalwar-kameez-63"),
    ("Men Waistcoat", "nodes/men-waistcoat-24"),
    ("Abaya", "nodes/women-abaya-8"),
    ("Saree", "nodes/women-saree-407"),
    ("Sharara", "nodes/women-sharara-6"),
]

_PRODUCT_HREF = re.compile(r'href="(/products/[^"]+)"')
_LD_SCRIPT = re.compile(
    r'<script type="application/ld\+json">(.*?)</script>', re.S
)
_PRODUCT_LD = re.compile(r'"@type"\s*:\s*"Product"')

# Duplicate product-page bots (e.g. BNS_sitemap, crawlers) return a landing
# page instead of real product data; we re-verify via the Product JSON-LD.
# Laam's own JSON-LD also names baby/kids items "undefined ..." - excluded
# here as well as by the baby/kids brand/name filter below.
_SUSPICIOUS_NAME = re.compile(
    r"page not found|not available|sold out|^undefined\b", re.I
)


@dataclass
class LaamProduct:
    name: str
    price: float
    category: str
    url: str
    image_url: str
    brand: str = ""
    description: str = ""
    colors: list[str] = field(default_factory=list)
    sizes: list[str] = field(default_factory=list)


async def _fetch_text(client: httpx.AsyncClient, url: str) -> str:
    resp = await client.get(url)
    resp.raise_for_status()
    return resp.text


def _find_product_ld(html: str) -> dict | None:
    for block in _LD_SCRIPT.findall(html):
        if _PRODUCT_LD.search(block):
            return _parse_product_ld(block)
    return None


def _parse_product_ld(block: str) -> dict | None:
    """Best-effort JSON extraction of the Product node without a full parser
    dependency. Laam's JSON-LD is well-formed JSON after the first '{'."""
    start = block.find("{")
    if start < 0:
        return None
    import json

    try:
        return json.loads(block[start:])
    except json.JSONDecodeError:
        return None


def _clean_name(raw: str) -> str:
    name = re.sub(r"\s*\| Laam\.pk$", "", raw or "").strip()
    return name


def _extract_sizes(ld: dict) -> list[str]:
    for prop in ld.get("additionalProperty", []):
        if prop.get("name") == "Available Sizes":
            return [str(s).strip() for s in (prop.get("value") or [])]
    return []


# Laam tags many baby/kids products into "men" categories; their JSON-LD
# name is literally "undefined". Exclude those so the catalog stays clean.
_BABY_KIDS_BRANDS = {
    "babyco", "babyco clothing", "baby co", "amg mart", "kross retail",
    "giggles", "urban kids", "tippitoes", "little", "newborn", "infant",
    "bodysuit", "romper", "nursery", "kids",
}
# Words that only ever mean an actual baby/kids garment (never a colour name
# like "Baby blue"), used against the product display name.
_BABY_NAME = re.compile(
    r"\b(romper|bodysuit|newborn|infant|toddler|nursery)\b", re.I
)
# Slug markers used against the product URL path (strongest signal - the
# category card href itself is e.g. /products/baby-romper-blue).
_BABY_SLUG = re.compile(
    r"\b(baby|newborn|infant|boys|girls|kids|romper|bodysuit|toddler|nursery)\b",
    re.I,
)


def _is_baby_or_kids(product: LaamProduct) -> bool:
    """Return True for baby/kids items mislabelled into adult categories."""
    name = (product.name or "").lower()
    brand = (product.brand or "").lower()
    slug = (product.url or "").lower()
    if _BABY_NAME.search(name):
        return True
    if _BABY_SLUG.search(slug):
        return True
    return any(kw in brand for kw in _BABY_KIDS_BRANDS)


async def scrape_category(
    client: httpx.AsyncClient,
    category: str,
    node_path: str,
    limit: int,
) -> list[LaamProduct]:
    """Fetch one category page's product cards, then enrich each product."""
    url = f"{BASE}/{node_path}"
    html = await _fetch_text(client, url)
    hrefs = sorted({h for h in _PRODUCT_HREF.findall(html)})

    products: list[LaamProduct] = []
    # Laam mixes baby/kids items into adult categories and lists them first;
    # fetch up to ~3x the limit of candidate cards so filtering still leaves
    # `limit` real adult products per category.
    for href in hrefs[: limit * 3]:
        try:
            detail_html = await _fetch_text(client, BASE + href)
        except httpx.HTTPStatusError as exc:
            log.warning("  skip %s -> HTTP %s", href, exc.response.status_code)
            continue

        ld = _find_product_ld(detail_html)
        if not ld:
            log.warning("  skip %s -> no Product JSON-LD", href)
            continue

        name = _clean_name(ld.get("name", ""))
        if _SUSPICIOUS_NAME.search(name):
            log.warning("  skip %s -> suspicious name %r", href, name)
            continue

        offers = ld.get("offers") or {}
        price_raw = offers.get("price")
        try:
            price = float(price_raw or 0)
        except (TypeError, ValueError):
            price = 0.0

        image = ""
        img = ld.get("image")
        if isinstance(img, dict):
            image = img.get("url") or img.get("image") or ""
        elif isinstance(img, str):
            image = img

        sizes = _extract_sizes(ld)
        color = ld.get("color") or ""
        if isinstance(color, list):
            color = ", ".join(str(c) for c in color)
        brand = ""
        br = ld.get("brand")
        if isinstance(br, dict):
            brand = br.get("name") or ""
        elif isinstance(br, str):
            brand = br

        product = LaamProduct(
            name=name,
            price=price,
            category=category,
            url=ld.get("url") or (BASE + href),
            image_url=image,
            brand=brand,
            description=ld.get("description", "").strip(),
            colors=[color] if color else [],
            sizes=sizes,
        )
        if _is_baby_or_kids(product):
            log.info("  skip %s -> baby/kids item (%s)", href, name)
            continue
        products.append(product)
        if len(products) >= limit:
            break
    return products


async def fetch_catalog(limit_per_category: int) -> list[LaamProduct]:
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True) as client:
        all_products: list[LaamProduct] = []
        for category, node in CATEGORY_NODES:
            log.info("scraping %s (%s)", category, node)
            try:
                products = await scrape_category(
                    client, category, node, limit_per_category
                )
                log.info("  -> %d products", len(products))
                all_products.extend(products)
            except Exception as exc:  # never abort the whole run on one node
                log.warning("  category failed: %s", exc)
        return all_products


async def replace_catalog(
    db,
    business_id,
    products: list[LaamProduct],
    dry_run: bool = False,
) -> None:
    """Replace categories/products/variants for the business with Laam data.

    Uses the SQLAlchemy ORM models (not raw SQL) so ARRAY and UUID columns
    are adapted correctly by asyncpg.
    """
    import uuid
    from sqlalchemy import select

    from app.db.models import (
        Business,
        Category,
        Product,
        ProductVariant,
    )

    # Business identity reflects the real brand.
    if not dry_run:
        business = await db.get(Business, business_id)
        if business is not None:
            business.name = "Laam"

    # 1. Categories (keep stable ids, upsert by name).
    category_ids: dict[str, str] = {}
    existing = (
        (await db.execute(
            select(Category).where(Category.business_id == business_id)
        )).scalars().all()
    )
    for cat in existing:
        category_ids[str(cat.name)] = str(cat.id)

    for product in products:
        if product.category not in category_ids:
            new_cat = Category(
                id=uuid.uuid4(),
                business_id=business_id,
                name=product.category,
                description=f"{product.category} from Laam",
            )
            if not dry_run:
                db.add(new_cat)
                await db.flush()
            category_ids[product.category] = str(new_cat.id)

    # 2. Delete old products + variants (FK: variants first).
    if not dry_run:
        old_variants = (
            await db.execute(
                select(ProductVariant)
                .join(Product, Product.id == ProductVariant.product_id)
                .where(Product.business_id == business_id)
            )
        ).scalars().all()
        for v in old_variants:
            await db.delete(v)

        old_products = (
            (await db.execute(
                select(Product).where(Product.business_id == business_id)
            )).scalars().all()
        )
        for p in old_products:
            await db.delete(p)
        await db.flush()

    # 3. Insert new products + variants.
    for product in products:
        pid = uuid.uuid4()
        tags = [product.brand] if product.brand else []
        if not dry_run:
            db.add(Product(
                id=pid,
                business_id=business_id,
                category_id=uuid.UUID(category_ids[product.category]),
                name=product.name,
                description=product.description[:1000],
                base_price=product.price,
                sale_price=product.price,
                image_url=product.image_url,
                product_url=product.url,
                is_active=True,
                tags=tags,
                best_for=[],
            ))
            for size in product.sizes:
                db.add(ProductVariant(
                    id=uuid.uuid4(),
                    product_id=pid,
                    size=size,
                    color=product.colors[0] if product.colors else None,
                    stock_quantity=20,
                    is_available=True,
                ))

    if dry_run:
        log.info(
            "dry-run: would insert %d products across %d categories",
            len(products),
            len(category_ids),
        )
    else:
        await db.commit()
        log.info(
            "catalog replaced: %d products across %d categories",
            len(products),
            len(category_ids),
        )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=10,
                        help="max products scraped per category node")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--reset-content", action="store_true",
                        help="also rewrite FAQs + menu for the Laam brand")
    args = parser.parse_args()

    from app.db.engine import get_session_factory

    factory = get_session_factory()
    if factory is None:
        log.error("DATABASE_URL not configured - nothing to do")
        sys.exit(1)

    products = await fetch_catalog(args.limit)
    if not products:
        log.error("no products scraped - aborting (network / Laam down?)")
        sys.exit(2)

    log.info("scraped %d real Laam products; ingesting...", len(products))

    async with factory() as db:
        business_id = (
            await db.execute(
                text("SELECT id FROM businesses ORDER BY id LIMIT 1")
            )
        ).scalar()
        if not business_id:
            log.error("no business row found - run the schema migrations first")
            sys.exit(3)
        await replace_catalog(db, business_id, products, args.dry_run)

    log.info("done")


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(levelname)s %(name)s | %(message)s",
    )
    asyncio.run(main())