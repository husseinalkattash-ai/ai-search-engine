import unittest
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient

import main


class DummyModel:
    def encode(self, _text):
        return [0.01] * main.EMBEDDING_DIM


class FakeCategoryQuery:
    def __init__(self, categories):
        self.categories = categories

    def filter(self, *_args, **_kwargs):
        return self

    def distinct(self):
        return self

    def all(self):
        return [(category,) for category in self.categories]


class FakeCategoryDB:
    def __init__(self, categories):
        self.categories = categories

    def query(self, *_args, **_kwargs):
        return FakeCategoryQuery(self.categories)


class FakeSearchQuery:
    def filter(self, *_args, **_kwargs):
        return self

    def with_entities(self, *_args, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def all(self):
        return [("101", 0.15), ("102", 1.60)]


class FakeSearchDB:
    def query(self, *_args, **_kwargs):
        return FakeSearchQuery()

    def rollback(self):
        return None


class FakeSyncQuery:
    def filter(self, *_args, **_kwargs):
        return self

    def first(self):
        return None


class FakeSyncDB:
    def __init__(self):
        self.added = []
        self.committed = False

    def query(self, *_args, **_kwargs):
        return FakeSyncQuery()

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed = True

    def rollback(self):
        return None


@asynccontextmanager
async def fake_lifespan(_app):
    main.ml_models["embedding_model"] = DummyModel()
    yield
    main.ml_models.clear()


class Priority0Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        main.app.router.lifespan_context = fake_lifespan

    def setUp(self):
        self.db = FakeSearchDB()

        def override_get_db():
            yield self.db

        main.app.dependency_overrides[main.get_db] = override_get_db
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        main.app.dependency_overrides.clear()

    def test_search_rejects_empty_query(self):
        response = self.client.post("/search", json={"query": "   "})
        self.assertEqual(response.status_code, 422)

    def test_search_rejects_limit_too_low(self):
        response = self.client.post("/search", json={"query": "python", "limit": 0})
        self.assertEqual(response.status_code, 422)

    def test_search_rejects_limit_too_high(self):
        response = self.client.post("/search", json={"query": "python", "limit": 51})
        self.assertEqual(response.status_code, 422)

    def test_search_rejects_negative_max_price(self):
        response = self.client.post("/search", json={"query": "python", "max_price": -1})
        self.assertEqual(response.status_code, 422)

    def test_sync_rejects_empty_fields(self):
        response = self.client.post(
            "/sync/course",
            json={
                "id": 1,
                "title": "   ",
                "description": "desc",
                "price": 10,
                "category": "dev",
                "is_active": True,
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_sync_rejects_negative_price(self):
        response = self.client.post(
            "/sync/course",
            json={
                "id": 1,
                "title": "title",
                "description": "desc",
                "price": -10,
                "category": "dev",
                "is_active": True,
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_sync_accepts_valid_payload(self):
        self.db = FakeSyncDB()

        def override_get_db():
            yield self.db

        main.app.dependency_overrides[main.get_db] = override_get_db

        response = self.client.post(
            "/sync/course",
            json={
                "id": 100,
                "title": "FastAPI Basics",
                "description": "Learn API development",
                "price": 19.0,
                "category": "backend",
                "is_active": True,
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["id"], "100")
        self.assertTrue(self.db.committed)

    def test_search_score_is_sql_derived_and_clamped(self):
        response = self.client.post("/search", json={"query": "python", "limit": 2})
        self.assertEqual(response.status_code, 200)

        body = response.json()
        self.assertEqual(len(body), 2)
        self.assertEqual(body[0]["id"], "101")
        self.assertAlmostEqual(body[0]["score"], 0.85, places=6)
        self.assertEqual(body[1]["id"], "102")
        self.assertEqual(body[1]["score"], 0.0)

    def test_x_request_id_header_exists(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers.get("X-Request-ID"))

    def test_infer_max_price_from_query(self):
        extracted = main.infer_max_price_from_query("kids tennis camp under 300")
        self.assertEqual(extracted, 300.0)

    def test_infer_max_price_from_between_query(self):
        extracted = main.infer_max_price_from_query("kids camp between 120 and 260")
        self.assertEqual(extracted, 260.0)

    def test_infer_category_from_query(self):
        fake_db = FakeCategoryDB(["Ballbini", "Tennis", "Camp Advanced"])
        extracted = main.infer_category_from_query("find ballbini for kids", fake_db)
        self.assertEqual(extracted, "Ballbini")


if __name__ == "__main__":
    unittest.main()
