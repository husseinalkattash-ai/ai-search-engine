from typing import Any, Optional

import httpx
from fastapi import HTTPException

from app.config import (
    UPSTREAM_COURSES_URL,
    UPSTREAM_PAGE_SIZE,
    UPSTREAM_SEARCH_BY_NAME_ONLY,
    UPSTREAM_TIMEOUT_SECONDS,
)
from app.logging_utils import log_event
from app.text_processing import (
    build_index_text,
    coerce_float,
    first_non_empty_text,
)


def build_upstream_payload(page_index: int, sync_from: str, page_size: int) -> dict[str, Any]:
    return {
        "searchText": "",
        "searchByNameOnly": UPSTREAM_SEARCH_BY_NAME_ONLY,
        "from": sync_from,
        "to": None,
        "placesIds": [],
        "categoriesOneIds": [],
        "categoriesTwoIds": [],
        "placesNames": [],
        "offerStatuses": [],
        "categoriesOneNames": [],
        "categoriesTwoNames": [],
        "pagingParameters": {
            "pageIndex": page_index,
            "pageSize": page_size,
        },
    }


def extract_upstream_items(body: Any) -> list[dict[str, Any]]:
    if isinstance(body, list):
        return [item for item in body if isinstance(item, dict)]

    if isinstance(body, dict):
        for key in ("items", "data", "results"):
            value = body.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
            if isinstance(value, dict):
                for nested_key in ("items", "data", "results"):
                    nested_value = value.get(nested_key)
                    if isinstance(nested_value, list):
                        return [item for item in nested_value if isinstance(item, dict)]

    raise ValueError("Unsupported upstream response structure")


def fetch_upstream_page(
    page_index: int,
    sync_from: str,
    request_id: str,
    page_size: Optional[int] = None,
) -> list[dict[str, Any]]:
    payload = build_upstream_payload(
        page_index=page_index,
        sync_from=sync_from,
        page_size=page_size or UPSTREAM_PAGE_SIZE,
    )
    try:
        with httpx.Client(timeout=UPSTREAM_TIMEOUT_SECONDS) as client:
            response = client.post(UPSTREAM_COURSES_URL, json=payload)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        response_body = exc.response.text[:500] if exc.response is not None else ""
        status_code = exc.response.status_code if exc.response is not None else None
        log_event(
            "error",
            "upstream_fetch_failed",
            request_id=request_id,
            page_index=page_index,
            status_code=status_code,
            response_body=response_body,
        )
        raise HTTPException(status_code=502, detail="Upstream API returned an error") from exc
    except httpx.RequestError as exc:
        log_event(
            "error",
            "upstream_fetch_failed",
            request_id=request_id,
            page_index=page_index,
            error_type=exc.__class__.__name__,
            error_message=str(exc),
        )
        raise HTTPException(status_code=502, detail="Upstream API is unreachable") from exc

    try:
        parsed_body = response.json()
    except ValueError as exc:
        log_event(
            "error",
            "upstream_fetch_failed",
            request_id=request_id,
            page_index=page_index,
            error_type="InvalidJSON",
        )
        raise HTTPException(status_code=502, detail="Invalid response from upstream API") from exc

    try:
        return extract_upstream_items(parsed_body)
    except ValueError as exc:
        log_event(
            "error",
            "upstream_fetch_failed",
            request_id=request_id,
            page_index=page_index,
            error_type="UnsupportedResponseShape",
        )
        raise HTTPException(status_code=502, detail="Unsupported upstream response format") from exc


def map_upstream_course(dto: dict[str, Any]) -> dict[str, Any]:
    external_id = first_non_empty_text(dto.get("id"))
    if not external_id:
        raise ValueError("Course DTO missing id")

    name = first_non_empty_text(dto.get("name"), default="Unnamed course")
    category_name = first_non_empty_text(dto.get("categoryName"))
    category_two_name = first_non_empty_text(dto.get("categoryTwoName"))
    category = category_name or category_two_name or "unknown"
    sport_hall_name = first_non_empty_text(dto.get("sportHallName"))
    location = first_non_empty_text(dto.get("location"))
    date_as_string = first_non_empty_text(dto.get("dateAsString"))

    appointments_raw = dto.get("formattedAppointments")
    appointments_text = ""
    if isinstance(appointments_raw, list):
        cleaned = [str(item).strip() for item in appointments_raw if str(item).strip()]
        appointments_text = " | ".join(cleaned)

    price_for_members = coerce_float(dto.get("priceForMembers"))
    other_price = coerce_float(dto.get("otherPrice"))
    if price_for_members is not None:
        price = price_for_members
    elif other_price is not None:
        price = other_price
    else:
        price = 0.0

    is_active = bool(dto.get("isRegistrationPossible", False))
    text_content = build_index_text(
        name=name,
        category_name=category_name,
        sport_hall_name=sport_hall_name,
        location=location,
        date_as_string=date_as_string,
        appointments_text=appointments_text,
    )
    if not text_content:
        text_content = f"Name: {name}"

    return {
        "external_id": external_id,
        "text_content": text_content,
        "price": max(0.0, float(price)),
        "category": category,
        "is_active": is_active,
    }

