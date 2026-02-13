import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from sentence_transformers import SentenceTransformer
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import (
    DATABASE_URL,
    EMBEDDING_DIM,
    LOG_LEVEL,
    MODEL_NAME,
    parse_bool_env,
    UPSTREAM_ADMIN_KEY as CONFIG_UPSTREAM_ADMIN_KEY,
    UPSTREAM_COURSES_URL,
    UPSTREAM_PAGE_SIZE as CONFIG_UPSTREAM_PAGE_SIZE,
    UPSTREAM_SEARCH_BY_NAME_ONLY,
    UPSTREAM_TIMEOUT_SECONDS,
)
from app.database import (
    Base,
    CourseIndex,
    SessionLocal,
    engine,
    init_db,
    migrate_external_id_to_string_if_needed,
    upsert_course_index as db_upsert_course_index,
)
from app.logging_utils import get_request_id, log_event, logger
from app.schemas import CourseSyncInput, SearchRequest, SearchResult, UpstreamSyncResponse
from app.text_processing import (
    build_index_text,
    coerce_float,
    first_non_empty_text,
    infer_category_from_query,
    infer_max_price_from_query,
)
from app.upstream import build_upstream_payload, extract_upstream_items
from app.upstream import fetch_upstream_page as upstream_fetch_upstream_page
from app.upstream import map_upstream_course

# Compatibility exports preserved for tests and external imports.
UPSTREAM_ADMIN_KEY = CONFIG_UPSTREAM_ADMIN_KEY
UPSTREAM_PAGE_SIZE = CONFIG_UPSTREAM_PAGE_SIZE


# Loaded resources cache
ml_models: dict[str, Any] = {}


def get_embedding_model() -> SentenceTransformer:
    model = ml_models.get("embedding_model")
    if model is None:
        raise KeyError("embedding_model is not loaded")
    return model


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def fetch_upstream_page(page_index: int, sync_from: str, request_id: str) -> list[dict[str, Any]]:
    return upstream_fetch_upstream_page(
        page_index=page_index,
        sync_from=sync_from,
        request_id=request_id,
        page_size=UPSTREAM_PAGE_SIZE,
    )


upsert_course_index = db_upsert_course_index


@asynccontextmanager
async def lifespan(app: FastAPI):
    log_event("info", "model_loading_started", model=MODEL_NAME)
    ml_models["embedding_model"] = SentenceTransformer(MODEL_NAME)
    log_event("info", "model_loading_completed", model=MODEL_NAME)
    init_db()
    yield
    ml_models.clear()
    log_event("info", "model_cache_cleared")


app = FastAPI(lifespan=lifespan, title="AI Course Search Engine")


@app.middleware("http")
async def request_logging_middleware(request: Request, call_next):
    request_id = str(uuid.uuid4())
    request.state.request_id = request_id
    start = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        log_event(
            "error",
            "request_exception",
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            latency_ms=latency_ms,
            error_type=exc.__class__.__name__,
            error_message=str(exc),
        )
        raise

    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    log_event(
        "info",
        "request_complete",
        request_id=request_id,
        method=request.method,
        path=request.url.path,
        status_code=response.status_code,
        latency_ms=latency_ms,
    )
    return response


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@app.get("/health")
def health_check():
    return {"status": "running", "model": MODEL_NAME}


@app.post("/sync/course")
def sync_course(item: CourseSyncInput, request: Request, db: Session = Depends(get_db)):
    request_id = get_request_id(request)
    try:
        model = get_embedding_model()
        full_text = f"{item.title}. {item.description}"
        vector = model.encode(f"passage: {full_text}")

        action = upsert_course_index(
            db=db,
            external_id=item.id,
            text_content=full_text,
            price=item.price,
            category=item.category,
            is_active=item.is_active,
            embedding=vector,
        )
        db.commit()
        return {"status": "success", "action": action, "id": item.id}
    except HTTPException:
        raise
    except (KeyError, SQLAlchemyError) as exc:
        db.rollback()
        log_event(
            "error",
            "sync_course_failure",
            endpoint="/sync/course",
            request_id=request_id,
            error_type=exc.__class__.__name__,
            error_message=str(exc),
        )
        raise HTTPException(status_code=500, detail="Internal server error") from exc
    except Exception as exc:
        db.rollback()
        log_event(
            "error",
            "sync_course_failure",
            endpoint="/sync/course",
            request_id=request_id,
            error_type=exc.__class__.__name__,
            error_message=str(exc),
        )
        raise HTTPException(status_code=500, detail="Internal server error") from exc


@app.post("/sync/upstream", response_model=UpstreamSyncResponse)
def sync_upstream_courses(
    request: Request,
    x_admin_key: Optional[str] = Header(default=None, alias="X-Admin-Key"),
    db: Session = Depends(get_db),
):
    request_id = get_request_id(request)

    if not UPSTREAM_ADMIN_KEY:
        raise HTTPException(status_code=503, detail="UPSTREAM_ADMIN_KEY is not configured")
    if x_admin_key != UPSTREAM_ADMIN_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing admin key")

    model = get_embedding_model()
    started_at = time.perf_counter()
    sync_from = utc_now_iso()

    pages_fetched = 0
    records_fetched = 0
    created = 0
    updated = 0
    failed = 0
    page_index = 1

    log_event(
        "info",
        "upstream_sync_started",
        request_id=request_id,
        sync_from=sync_from,
        page_size=UPSTREAM_PAGE_SIZE,
    )

    while True:
        items = fetch_upstream_page(page_index=page_index, sync_from=sync_from, request_id=request_id)
        pages_fetched += 1
        page_count = len(items)
        records_fetched += page_count

        log_event(
            "info",
            "upstream_page_fetched",
            request_id=request_id,
            page_index=page_index,
            records_in_page=page_count,
        )

        if page_count == 0:
            break

        for dto in items:
            try:
                mapped = map_upstream_course(dto)
                vector = model.encode(f"passage: {mapped['text_content']}")
                with db.begin_nested():
                    action = upsert_course_index(
                        db=db,
                        external_id=mapped["external_id"],
                        text_content=mapped["text_content"],
                        price=mapped["price"],
                        category=mapped["category"],
                        is_active=mapped["is_active"],
                        embedding=vector,
                    )
                    db.flush()

                if action == "created":
                    created += 1
                else:
                    updated += 1
            except Exception as exc:
                failed += 1
                log_event(
                    "error",
                    "sync_record_failed",
                    request_id=request_id,
                    page_index=page_index,
                    external_id=str(dto.get("id")) if isinstance(dto, dict) else "unknown",
                    error_type=exc.__class__.__name__,
                    error_message=str(exc),
                )

        try:
            db.commit()
        except SQLAlchemyError as exc:
            db.rollback()
            log_event(
                "error",
                "upstream_sync_commit_failed",
                request_id=request_id,
                page_index=page_index,
                error_type=exc.__class__.__name__,
                error_message=str(exc),
            )
            raise HTTPException(status_code=500, detail="Internal server error") from exc

        if page_count < UPSTREAM_PAGE_SIZE:
            break
        page_index += 1

    duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
    log_event(
        "info",
        "upstream_sync_completed",
        request_id=request_id,
        pages_fetched=pages_fetched,
        records_fetched=records_fetched,
        created=created,
        updated=updated,
        failed=failed,
        duration_ms=duration_ms,
    )

    return UpstreamSyncResponse(
        status="success",
        pages_fetched=pages_fetched,
        records_fetched=records_fetched,
        created=created,
        updated=updated,
        failed=failed,
        duration_ms=duration_ms,
    )


@app.post("/search", response_model=List[SearchResult])
def search_courses(payload: SearchRequest, request: Request, db: Session = Depends(get_db)):
    request_id = get_request_id(request)
    try:
        model = get_embedding_model()
        query_vector = model.encode(f"query: {payload.query}")

        resolved_max_price = payload.max_price
        resolved_category = payload.category

        if resolved_max_price is None:
            resolved_max_price = infer_max_price_from_query(payload.query)
        if not resolved_category:
            resolved_category = infer_category_from_query(payload.query, db)

        if resolved_max_price is not None or resolved_category is not None:
            log_event(
                "info",
                "search_filters_inferred",
                request_id=request_id,
                inferred_max_price=resolved_max_price if payload.max_price is None else None,
                inferred_category=resolved_category if payload.category is None else None,
            )

        sql_query = db.query(CourseIndex)
        if resolved_max_price is not None:
            sql_query = sql_query.filter(CourseIndex.price <= resolved_max_price)
        if resolved_category:
            sql_query = sql_query.filter(CourseIndex.category == resolved_category)
        sql_query = sql_query.filter(CourseIndex.is_active.is_(True))

        distance_expr = CourseIndex.embedding.cosine_distance(query_vector).label("distance")
        results = (
            sql_query.with_entities(CourseIndex.external_id, distance_expr)
            .order_by(distance_expr)
            .limit(payload.limit)
            .all()
        )

        response = []
        for external_id, distance in results:
            score = max(0.0, min(1.0, 1.0 - float(distance)))
            response.append({"id": str(external_id), "score": score})
        return response
    except HTTPException:
        raise
    except (KeyError, SQLAlchemyError) as exc:
        db.rollback()
        log_event(
            "error",
            "search_courses_failure",
            endpoint="/search",
            request_id=request_id,
            error_type=exc.__class__.__name__,
            error_message=str(exc),
        )
        raise HTTPException(status_code=500, detail="Internal server error") from exc
    except Exception as exc:
        db.rollback()
        log_event(
            "error",
            "search_courses_failure",
            endpoint="/search",
            request_id=request_id,
            error_type=exc.__class__.__name__,
            error_message=str(exc),
        )
        raise HTTPException(status_code=500, detail="Internal server error") from exc
