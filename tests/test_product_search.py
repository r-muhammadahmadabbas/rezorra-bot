import unittest

from app import data
from app.conversation.context import Context
from app.conversation.engine import StateMachineEngine
from app.conversation.states.main_menu import MainMenuState
from app.conversation.states.product_discovery import ProductDiscoveryState
from app.conversation.states.search_results import SearchResultsState
from app.product_search import ProductSearchIndex, normalize_query
import app.product_search as product_search


def product(
    name: str,
    *,
    tags: list[str],
    best_for: list[str] | None = None,
    image_url: str = "",
    category: str = "",
) -> data.Product:
    slug = name.lower().replace(" ", "-")
    return data.Product(
        name=name,
        price=1000,
        sizes=["S", "M"],
        stock=10,
        description=f"{name} collection",
        url=f"https://rezorra.com/products/{slug}",
        image_url=image_url,
        id=slug,
        category=category,
        tags=tags,
        best_for=best_for or [],
    )


class ProductSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.products = [
            product("Embroidered Kurti", tags=["embroidered", "dress"], best_for=["eid"]),
            product("Classic Cotton Trouser", tags=["cotton", "trouser"]),
            product("Floral Lawn Suit", tags=["lawn", "summer", "dress"]),
            product("Silk Party Shirt", tags=["silk", "party"]),
        ]
        self.index = ProductSearchIndex(self.products, enable_semantic=False)

    def test_normalizes_common_roman_urdu(self) -> None:
        self.assertEqual(normalize_query("EID pehnay wali dress!!!"), "eid pehenay dress")

    def test_customer_style_query_ranks_relevant_item(self) -> None:
        page = self.index.search("eid pehnay embroidered dress")
        self.assertFalse(page.no_match)
        self.assertEqual(page.results[0].product.name, "Embroidered Kurti")
        self.assertLessEqual(len(page.results), 5)

    def test_unrelated_query_is_rejected(self) -> None:
        page = self.index.search("mobile charger for car")
        self.assertTrue(page.no_match)
        self.assertEqual(page.results, [])

    def test_cosine_similarity_can_rank_a_semantic_match(self) -> None:
        class FakeNumpy:
            @staticmethod
            def dot(matrix, vector):
                return [sum(left * right for left, right in zip(row, vector)) for row in matrix]

        class FakeEmbeddingModel:
            def encode(self, values, **_kwargs):
                if isinstance(values, list):
                    return [[1.0, 0.0], [0.0, 1.0]]
                return [1.0, 0.0]

        products = [
            product("First Product", tags=["alpha"]),
            product("Second Product", tags=["beta"]),
        ]
        previous_numpy = product_search.np
        product_search.np = FakeNumpy()
        try:
            index = ProductSearchIndex(products, semantic_model=FakeEmbeddingModel())
            page = index.search("meaning based request")
        finally:
            product_search.np = previous_numpy

        self.assertEqual(page.results[0].product.id, "first-product")
        self.assertEqual(page.results[0].semantic_score, 1.0)

    def test_results_are_capped_and_show_more_has_no_duplicates(self) -> None:
        products = [product(f"Cotton Item {index}", tags=["cotton"]) for index in range(8)]
        index = ProductSearchIndex(products, enable_semantic=False)

        first = index.search("cotton", limit=5)
        second = index.search("cotton", offset=first.next_offset or 0, limit=5)

        self.assertEqual(len(first.results), 5)
        self.assertTrue(first.has_more)
        self.assertEqual(len(second.results), 3)
        first_ids = {match.product.id for match in first.results}
        second_ids = {match.product.id for match in second.results}
        self.assertTrue(first_ids.isdisjoint(second_ids))
        self.assertFalse(second.has_more)

    def test_invalid_page_arguments_fail_early(self) -> None:
        with self.assertRaises(ValueError):
            self.index.search("cotton", limit=2)
        with self.assertRaises(ValueError):
            self.index.search("cotton", offset=-1)

    def test_category_filter_scopes_results(self) -> None:
        products = [
            product("Cotton Item", tags=["cotton"], category="Clothing"),
            product("Silk Shirt", tags=["silk"], category="Shirts"),
        ]
        index = ProductSearchIndex(products, enable_semantic=False)
        # Empty query + category lists the whole category (score floored >= min).
        page = index.search("", category="Shirts")
        self.assertEqual(len(page.results), 1)
        self.assertEqual(page.results[0].product.name, "Silk Shirt")
        # A real query is still scoped to the category.
        page2 = index.search("shirt", category="Shirts")
        self.assertEqual(len(page2.results), 1)
        self.assertEqual(page2.results[0].product.name, "Silk Shirt")

    def test_stale_intents_dont_map_to_recommendation(self) -> None:
        from app.data import canonical_intent
        for stale in ("product_price", "product_sizes", "product_stock", "price", "stock"):
            self.assertIsNone(canonical_intent(stale), f"{stale} should not map to a route")
        self.assertEqual(canonical_intent("product_recommendation"), "recommendation")
        self.assertEqual(canonical_intent("category_browse"), "category")


class ProductSearchFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_catalog = data.ACTIVE
        self.previous_transformer = product_search.SentenceTransformer
        self.previous_numpy = product_search.np
        product_search.SentenceTransformer = None
        product_search.np = None
        products = [
            product(
                f"Cotton Item {index}",
                tags=["cotton"],
                image_url=f"https://img.example/cotton-{index}.jpg",
            )
            for index in range(8)
        ]
        data.set_active(data.Catalog(products=products, menu=data.SEED.menu))

    def tearDown(self) -> None:
        product_search.SentenceTransformer = self.previous_transformer
        product_search.np = self.previous_numpy
        data.set_active(self.previous_catalog)

    def test_query_renders_image_cards_and_show_more_continues(self) -> None:
        context = Context(current_state=ProductDiscoveryState())
        engine = StateMachineEngine(context)

        first = engine.process_message("cotton")
        self.assertIsInstance(context.current_state, SearchResultsState)
        self.assertEqual(len(first.metadata["interactive"]["cards"]), 3)
        first_links = {card["link"] for card in first.metadata["interactive"]["cards"]}
        first_buttons = [button["id"] for button in first.metadata["interactive"]["buttons"]]
        self.assertEqual(first_buttons, ["show_more", "main_menu"])

        second = engine.process_message("show_more")
        second_links = {card["link"] for card in second.metadata["interactive"]["cards"]}
        self.assertEqual(len(second_links), 3)
        self.assertTrue(first_links.isdisjoint(second_links))
        self.assertEqual(context.session_data["search_offset"], 6)

    def test_search_menu_tap_enters_product_discovery(self) -> None:
        context = Context(current_state=MainMenuState())
        transition = StateMachineEngine(context).process_message("recommendation")

        self.assertIsInstance(context.current_state, ProductDiscoveryState)
        self.assertIn("Tell me what you're looking for", transition.reply_text)
        button_ids = [button["id"] for button in transition.metadata["interactive"]["buttons"]]
        self.assertEqual(button_ids, ["main_menu"])

    def test_main_menu_keeps_query_reachable_for_resume(self) -> None:
        context = Context(current_state=ProductDiscoveryState())
        engine = StateMachineEngine(context)
        engine.process_message("cotton")

        transition = engine.process_message("main_menu")
        self.assertEqual(transition.metadata["interactive"]["type"], "list")
        self.assertEqual(context.session_data["search_query"], "cotton")
        self.assertIn("RESUME", transition.metadata["interactive"]["body"])

    def test_no_match_stays_in_discovery_with_navigation(self) -> None:
        context = Context(current_state=ProductDiscoveryState())
        transition = StateMachineEngine(context).process_message("mobile charger")

        self.assertIsInstance(context.current_state, ProductDiscoveryState)
        self.assertIn("couldn't find", transition.reply_text)
        button_ids = [button["id"] for button in transition.metadata["interactive"]["buttons"]]
        self.assertEqual(button_ids, ["main_menu"])

    def test_results_state_free_text_starts_new_search(self) -> None:
        """A typed product name in the results screen must trigger a fresh
        search rather than incrementing the stuck counter (Bug 2)."""
        context = Context(current_state=ProductDiscoveryState())
        engine = StateMachineEngine(context)
        engine.process_message("cotton")
        self.assertIsInstance(context.current_state, SearchResultsState)

        # Type a brand-new (matching) query while on the results screen.
        transition = engine.process_message("cotton item")
        self.assertEqual(context.current_state.name, SearchResultsState().name)
        self.assertEqual(context.session_data["search_query"], "cotton item")
        # Stays on the results screen with a fresh page of cards.
        self.assertEqual(transition.metadata["interactive"]["type"], "cards")

    def test_browse_category_lists_scoped_results(self) -> None:
        products = [
            product("Black Cotton Shirt", tags=["shirt", "cotton"], category="Men Shirts"),
            product("Embroidered Kurti", tags=["kurti"], category="Kurtis"),
            product("White Casual Shirt", tags=["cotton"], category="Men Shirts"),
        ]
        data.set_active(data.Catalog(products=products, categories=["Men Shirts", "Kurtis"], menu=data.SEED.menu))

        context = Context(current_state=MainMenuState())
        engine = StateMachineEngine(context)
        # Tap the Browse by Category menu row.
        transition = engine.process_message("category")
        self.assertEqual(transition.metadata["interactive"]["type"], "list")
        from app.conversation.states.category_browse import CategoryBrowseState
        self.assertIsInstance(context.current_state, CategoryBrowseState)

        # Tap a category row -> scoped results.
        page = engine.process_message("Kurtis")
        self.assertEqual(context.session_data["search_category"], "Kurtis")
        cards = page.metadata["interactive"]["cards"]
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["caption"].splitlines()[0], "*Embroidered Kurti*")


if __name__ == "__main__":
    unittest.main()
