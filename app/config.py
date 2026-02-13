import os


def parse_bool_env(name: str, default: bool) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://admin:adminpassword@localhost:5432/search_index_db",
)
MODEL_NAME = "intfloat/multilingual-e5-small"
EMBEDDING_DIM = 384
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

UPSTREAM_COURSES_URL = os.getenv(
    "UPSTREAM_COURSES_URL",
    "https://dcada-demo-kbs-api.memba.rocks/v2/CoursesAndCamps",
)
UPSTREAM_TIMEOUT_SECONDS = max(float(os.getenv("UPSTREAM_TIMEOUT_SECONDS", "30")), 1.0)
UPSTREAM_PAGE_SIZE = max(int(os.getenv("UPSTREAM_PAGE_SIZE", "100")), 1)
UPSTREAM_ADMIN_KEY = os.getenv("UPSTREAM_ADMIN_KEY", "").strip()
UPSTREAM_SEARCH_BY_NAME_ONLY = parse_bool_env("UPSTREAM_SEARCH_BY_NAME_ONLY", True)

