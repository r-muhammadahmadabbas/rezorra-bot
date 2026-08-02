import unittest

from app import data
from app.conversation.context import Context
from app.conversation.engine import StateMachineEngine
from app.conversation.states.main_menu import MainMenuState
from app.conversation.states.search_query import SearchQueryState
from app.conversation.states.search_results import SearchResultsState
from app.product_search import ProductSearchIndex, normalize_query
import app.product_search as product_search


def product(name: str, *, tags: list[str], best_for: list[str] | None = None) -> data.Product:
    return data.Product(
        name=name,
        price=1000,
        sizes=["S", "M"],
        stock=10,
        description=f"{name} collection",
        id=name.lower().replace(" ", "-"),
        tags=tags,
        best_for=best_for or [],
    )


class ProductSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        # Disable the optional model so tests are deterministic and never try to
        # download a model. Production uses the lazy default instead.
        self.products = [
            product("Embroidered Kurti", tags=["embroidered", "dress"], best_for=["eid"]),
            product("Classic Cotton Trouser", tags=["cotton", "trouser"]),
            product("Floral Lawn Suit", tags=["lawn", "summer", "dress"]),
            product("Silk Party Shirt", tags=["silk", "party"]),
        ]
        self.index = ProductSearchIndex(self.products, enable_semantic=False)

    def test_normalizes_common_roman_urdu(self) -> None:
        self.assertEqual(normalize_query("EID pehnay wali dress!!!"), "eid pehenay dress")

    def test_exact_product_and_customer_style_query_rank_relevant_item(self) -> None:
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
        products = [product(f"Cotton Item {i}", tags=["cotton"]) for i in range(8)]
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


class ProductSearchFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.previous_catalog = data.ACTIVE
        self.previous_transformer = product_search.SentenceTransformer
        self.previous_numpy = product_search.np
        product_search.SentenceTransformer = None
        product_search.np = None
        products = [product(f"Cotton Item {i}", tags=["cotton"]) for i in range(8)]
        data.set_active(data.Catalog(products=products, menu=data.SEED.menu))
        self.context = Context(current_state=SearchQueryState())
        self.engine = StateMachineEngine(self.context)

    def tearDown(self) -> None:
        product_search.SentenceTransformer = self.previous_transformer
        product_search.np = self.previous_numpy
        data.set_active(self.previous_catalog)

    def test_query_renders_first_page_immediately_and_show_more_continues(self) -> None:
        first = self.engine.process_message("cotton")

        self.assertIsInstance(self.context.current_state, SearchResultsState)
        self.assertEqual(len(first.metadata["products"]), 3)
        first_ids = {item["id"] for item in first.metadata["products"]}
        first_buttons = [button["id"] for button in first.metadata["interactive"]["buttons"]]
        self.assertEqual(first_buttons, ["show_more", "back", "main_menu"])

        second = self.engine.process_message("show_more")
        second_ids = {item["id"] for item in second.metadata["products"]}
        self.assertEqual(len(second_ids), 3)
        self.assertTrue(first_ids.isdisjoint(second_ids))
        self.assertEqual(self.context.session_data["search_next_offset"], 6)

    def test_find_products_menu_tap_enters_free_text_search(self) -> None:
        context = Context(current_state=MainMenuState())
        transition = StateMachineEngine(context).process_message("recommendation")

        self.assertIsInstance(context.current_state, SearchQueryState)
        self.assertIn("Tell me what you want", transition.reply_text)
        button_ids = [button["id"] for button in transition.metadata["interactive"]["buttons"]]
        self.assertEqual(button_ids, ["main_menu"])

    def test_main_menu_tap_clears_search_memory(self) -> None:
        self.engine.process_message("cotton")
        transition = self.engine.process_message("main_menu")

        self.assertEqual(transition.metadata["interactive"]["type"], "list")
        self.assertNotIn("search_query", self.context.session_data)
        self.assertNotIn("search_next_offset", self.context.session_data)

    def test_no_match_stays_in_query_state_with_navigation(self) -> None:
        transition = self.engine.process_message("mobile charger")

        self.assertIsInstance(self.context.current_state, SearchQueryState)
        self.assertIn("couldn't find", transition.reply_text)
        button_ids = [button["id"] for button in transition.metadata["interactive"]["buttons"]]
        self.assertEqual(button_ids, ["main_menu"])


if __name__ == "__main__":
    unittest.main()

