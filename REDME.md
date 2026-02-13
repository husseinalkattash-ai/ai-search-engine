# AI Service Documentation

## Overview

This service is a FastAPI-based semantic search engine for courses.

Core capabilities:
- Index courses with multilingual embeddings (`intfloat/multilingual-e5-small`).
- Store vectors in PostgreSQL with `pgvector` and HNSW index.
- Search courses semantically with optional metadata filters.
- Sync courses from an upstream API (`/v2/CoursesAndCamps`) via a secured endpoint.

## Architecture

- API: FastAPI (`main.py`)
- Embeddings: `sentence-transformers`
- Vector DB: PostgreSQL + `pgvector`
- ORM: SQLAlchemy
- Runtime: Docker / Docker Compose

## Data Model

Table: `courses_index`

- `external_id` (`string`, primary key)
- `price` (`float`)
- `category` (`string`)
- `is_active` (`bool`)
- `text_content` (`string`)
- `embedding` (`vector(384)`)

Notes:
- `external_id` is stored as string (UUID-compatible).
- Startup migration auto-converts old integer `external_id` to `VARCHAR` if needed.

## Environment Variables

### Required for upstream sync
- `UPSTREAM_ADMIN_KEY`

### Database / model
- `DATABASE_URL` (default: `postgresql://admin:adminpassword@localhost:5432/search_index_db`)
- `MODEL_NAME` is fixed in code to `intfloat/multilingual-e5-small`
- `LOG_LEVEL` (default: `INFO`)

### Upstream sync
- `UPSTREAM_COURSES_URL` (default: `https://dcada-demo-kbs-api.memba.rocks/v2/CoursesAndCamps`)
- `UPSTREAM_TIMEOUT_SECONDS` (default: `30`)
- `UPSTREAM_PAGE_SIZE` (default: `100`)
- `UPSTREAM_SEARCH_BY_NAME_ONLY` (default: `true`)

## API Endpoints

### `GET /health`
Returns service health.

Example response:
```json
{
  "status": "running",
  "model": "intfloat/multilingual-e5-small"
}
```

### `POST /sync/course`
Create/update a single course in the vector index.

Request:
```json
{
  "id": "79a9aaba-17b2-4108-8452-ae48ed5f2646",
  "title": "Ballbini Kurs 1",
  "description": "Course description",
  "price": 270.0,
  "category": "Ballbini",
  "is_active": true
}
```

Response:
```json
{
  "status": "success",
  "action": "created",
  "id": "79a9aaba-17b2-4108-8452-ae48ed5f2646"
}
```

Validation:
- `id`, `title`, `description`, `category`: non-empty
- `price >= 0`

### `POST /search`
Semantic search over indexed courses with optional filters.

Request:
```json
{
  "query": "kids tennis camp",
  "limit": 5,
  "max_price": 300,
  "category": "Ballbini"
}
```

Minimal request (supported):
```json
{
  "query": "kids tennis camp under 300 in Ballbini"
}
```

Response:
```json
[
  {
    "id": "79a9aaba-17b2-4108-8452-ae48ed5f2646",
    "score": 0.82
  }
]
```

Validation:
- `query`: non-empty
- `limit`: `1..50`
- `max_price >= 0` (if provided)

Behavior:
- Returns only records with `is_active = true`.
- Score is derived from SQL cosine distance and clamped to `0..1`.
- If `max_price` is not provided, service tries to infer it from `query` text (examples: `under 300`, `max 300`, `between 100 and 300`).
- If `category` is not provided, service tries to infer it by matching category names found in indexed data against the `query` text.
- Explicit `max_price`/`category` in request always override inferred values.

### `POST /sync/upstream`
Fetches all pages from the upstream API and upserts records into local index.

Headers:
- `X-Admin-Key: <UPSTREAM_ADMIN_KEY>`

Response:
```json
{
  "status": "success",
  "pages_fetched": 3,
  "records_fetched": 225,
  "created": 200,
  "updated": 20,
  "failed": 5,
  "duration_ms": 8532.16
}
```

Status behavior:
- `401`: missing/invalid admin key
- `503`: `UPSTREAM_ADMIN_KEY` not configured
- `502`: upstream call/response errors

## Upstream Sync Mapping Rules

For each upstream DTO:

- `external_id` <- `id` (required)
- `price` <- `priceForMembers`, fallback `otherPrice`, fallback `0.0`
- `category` <- `categoryName`, fallback `categoryTwoName`, fallback `"unknown"`
- `is_active` <- `isRegistrationPossible`
- `text_content` is built from:
  - `name`
  - `categoryName`
  - `sportHallName`
  - `location`
  - `dateAsString`
  - `formattedAppointments`

Embedding input format:
- Document: `passage: {text_content}`
- Query: `query: {query}`

## Pagination Behavior (`/sync/upstream`)

- Starts at page `1`.
- Requests `pageSize = UPSTREAM_PAGE_SIZE`.
- Stops when page is empty OR returned records are fewer than page size.
- Commits once per page.
- Per-record errors are isolated and counted in `failed` (sync continues).

## Request ID and Logging

- Each response includes `X-Request-ID`.
- Structured logs are emitted for:
  - request completion
  - request exception
  - upstream sync start/page/end
  - upstream fetch failures
  - per-record sync failures

## Local Run

### Docker Compose
```bash
docker compose up --build
```

Service URLs:
- API: `http://localhost:8000`
- PostgreSQL: `localhost:5432`

## Example cURL

### 1) Health
```bash
curl http://localhost:8000/health
```

### 2) Single course sync
```bash
curl -X POST http://localhost:8000/sync/course \
  -H "Content-Type: application/json" \
  -d '{
    "id":"79a9aaba-17b2-4108-8452-ae48ed5f2646",
    "title":"Ballbini Kurs 1",
    "description":"Montag Frühjahr/Sommer 2026",
    "price":270.0,
    "category":"Ballbini",
    "is_active":true
  }'
```

### 3) Search
```bash
curl -X POST http://localhost:8000/search \
  -H "Content-Type: application/json" \
  -d '{
    "query":"Ballbini Montag",
    "limit":5,
    "max_price":300
  }'
```

### 4) Upstream full sync
```bash
curl -X POST http://localhost:8000/sync/upstream \
  -H "X-Admin-Key: YOUR_ADMIN_KEY"
```

## Operational Notes

- Set `UPSTREAM_ADMIN_KEY` in production and do not expose `/sync/upstream` publicly without gateway/network controls.
- Tune `UPSTREAM_PAGE_SIZE` and `UPSTREAM_TIMEOUT_SECONDS` according to upstream latency.
- Monitor `failed` count in sync responses and logs (`upstream_fetch_failed`, `sync_record_failed`).
