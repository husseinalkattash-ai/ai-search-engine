import unittest
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient

import main


class DummyModel:
    def encode(self, _text):
        return [0.01] * main.EMBEDDING_DIM


class DummyNestedTransaction:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeSyncDB:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0
        self.flushes = 0

    def begin_nested(self):
        return DummyNestedTransaction()

    def flush(self):
        self.flushes += 1

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


@asynccontextmanager
async def fake_lifespan(_app):
    main.ml_models["embedding_model"] = DummyModel()
    yield
    main.ml_models.clear()


class Priority1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        main.app.router.lifespan_context = fake_lifespan

    def setUp(self):
        self.db = FakeSyncDB()
        self.original_fetch = main.fetch_upstream_page
        self.original_upsert = main.upsert_course_index
        self.original_admin_key = main.UPSTREAM_ADMIN_KEY
        self.original_page_size = main.UPSTREAM_PAGE_SIZE

        def override_get_db():
            yield self.db

        main.app.dependency_overrides[main.get_db] = override_get_db
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        main.app.dependency_overrides.clear()
        main.fetch_upstream_page = self.original_fetch
        main.upsert_course_index = self.original_upsert
        main.UPSTREAM_ADMIN_KEY = self.original_admin_key
        main.UPSTREAM_PAGE_SIZE = self.original_page_size

    def test_sync_upstream_requires_admin_key(self):
        main.UPSTREAM_ADMIN_KEY = "secret"
        response = self.client.post("/sync/upstream")
        self.assertEqual(response.status_code, 401)

    def test_sync_upstream_returns_503_if_admin_key_not_configured(self):
        main.UPSTREAM_ADMIN_KEY = ""
        response = self.client.post("/sync/upstream", headers={"X-Admin-Key": "secret"})
        self.assertEqual(response.status_code, 503)

    def test_mapping_uses_price_and_category_fallbacks(self):
        mapped = main.map_upstream_course(
            {
                "id": "course-1",
                "name": "Course 1",
                "priceForMembers": None,
                "otherPrice": 380.0,
                "categoryName": "",
                "categoryTwoName": "Camp",
                "isRegistrationPossible": True,
            }
        )
        self.assertEqual(mapped["external_id"], "course-1")
        self.assertEqual(mapped["price"], 380.0)
        self.assertEqual(mapped["category"], "Camp")
        self.assertTrue(mapped["is_active"])

    def test_mapping_sets_price_to_zero_when_missing(self):
        mapped = main.map_upstream_course({"id": "course-2", "name": "Course 2"})
        self.assertEqual(mapped["price"], 0.0)
        self.assertEqual(mapped["category"], "unknown")

    def test_sync_upstream_paginates_and_counts_created_updated(self):
        main.UPSTREAM_ADMIN_KEY = "secret"
        main.UPSTREAM_PAGE_SIZE = 2
        seen_ids = set()
        fetched_pages = []

        def fake_fetch(page_index, sync_from, request_id):
            fetched_pages.append(page_index)
            if page_index == 1:
                return [{"id": "id-1", "name": "A"}, {"id": "id-2", "name": "B"}]
            if page_index == 2:
                return [{"id": "id-2", "name": "B2"}]
            return []

        def fake_upsert(**kwargs):
            external_id = kwargs["external_id"]
            if external_id in seen_ids:
                return "updated"
            seen_ids.add(external_id)
            return "created"

        main.fetch_upstream_page = fake_fetch
        main.upsert_course_index = fake_upsert

        response = self.client.post("/sync/upstream", headers={"X-Admin-Key": "secret"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["pages_fetched"], 2)
        self.assertEqual(body["records_fetched"], 3)
        self.assertEqual(body["created"], 2)
        self.assertEqual(body["updated"], 1)
        self.assertEqual(body["failed"], 0)
        self.assertEqual(fetched_pages, [1, 2])
        self.assertEqual(self.db.commits, 2)

    def test_sync_upstream_isolates_bad_records(self):
        main.UPSTREAM_ADMIN_KEY = "secret"

        def fake_fetch(page_index, sync_from, request_id):
            return [{"id": "ok-1", "name": "Valid"}, {"name": "Missing id"}]

        def fake_upsert(**_kwargs):
            return "created"

        main.fetch_upstream_page = fake_fetch
        main.upsert_course_index = fake_upsert

        response = self.client.post("/sync/upstream", headers={"X-Admin-Key": "secret"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["created"], 1)
        self.assertEqual(body["failed"], 1)
        self.assertEqual(self.db.commits, 1)

    def test_sync_upstream_returns_expected_contract_and_request_id_header(self):
        main.UPSTREAM_ADMIN_KEY = "secret"

        def fake_fetch(page_index, sync_from, request_id):
            return []

        def fake_upsert(**_kwargs):
            return "created"

        main.fetch_upstream_page = fake_fetch
        main.upsert_course_index = fake_upsert

        response = self.client.post("/sync/upstream", headers={"X-Admin-Key": "secret"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers.get("X-Request-ID"))
        body = response.json()
        for key in (
            "status",
            "pages_fetched",
            "records_fetched",
            "created",
            "updated",
            "failed",
            "duration_ms",
        ):
            self.assertIn(key, body)

    def test_sync_upstream_upserts_on_repeated_runs(self):
        main.UPSTREAM_ADMIN_KEY = "secret"
        seen_ids = set()

        def fake_fetch(page_index, sync_from, request_id):
            return [{"id": "id-1", "name": "A"}]

        def fake_upsert(**kwargs):
            external_id = kwargs["external_id"]
            if external_id in seen_ids:
                return "updated"
            seen_ids.add(external_id)
            return "created"

        main.fetch_upstream_page = fake_fetch
        main.upsert_course_index = fake_upsert

        first = self.client.post("/sync/upstream", headers={"X-Admin-Key": "secret"})
        second = self.client.post("/sync/upstream", headers={"X-Admin-Key": "secret"})

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["created"], 1)
        self.assertEqual(first.json()["updated"], 0)
        self.assertEqual(second.json()["created"], 0)
        self.assertEqual(second.json()["updated"], 1)


if __name__ == "__main__":
    unittest.main()
