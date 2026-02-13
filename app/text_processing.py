import re
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.database import CourseIndex


def coerce_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def first_non_empty_text(*values: Any, default: str = "") -> str:
    for value in values:
        if isinstance(value, str):
            candidate = value.strip()
            if candidate:
                return candidate
    return default


def build_index_text(
    name: str,
    category_name: str,
    sport_hall_name: str,
    location: str,
    date_as_string: str,
    appointments_text: str,
) -> str:
    parts: list[str] = []
    if name:
        parts.append(f"Name: {name}")
    if category_name:
        parts.append(f"Category: {category_name}")
    if sport_hall_name:
        parts.append(f"Sport Hall: {sport_hall_name}")
    if location:
        parts.append(f"Location: {location}")
    if date_as_string:
        parts.append(f"Date: {date_as_string}")
    if appointments_text:
        parts.append(f"Appointments: {appointments_text}")
    return ". ".join(parts).strip()


def infer_max_price_from_query(query: str) -> Optional[float]:
    normalized_query = " ".join(query.lower().split())
    between_pattern = re.search(
        r"between\s*\$?\s*(\d+(?:\.\d+)?)\s*(?:and|-)\s*\$?\s*(\d+(?:\.\d+)?)",
        normalized_query,
    )
    if between_pattern:
        low = float(between_pattern.group(1))
        high = float(between_pattern.group(2))
        return max(low, high)

    single_value_patterns = [
        r"(?:under|below|less than|max(?:imum)?|up to|at most|<=)\s*\$?\s*(\d+(?:\.\d+)?)",
        r"\$?\s*(\d+(?:\.\d+)?)\s*(?:or less|and below|max)",
    ]

    for pattern in single_value_patterns:
        match = re.search(pattern, normalized_query)
        if match:
            return float(match.group(1))

    return None


def infer_category_from_query(query: str, db: Session) -> Optional[str]:
    normalized_query = " ".join(query.lower().split())
    category_rows = (
        db.query(CourseIndex.category)
        .filter(CourseIndex.category.isnot(None))
        .distinct()
        .all()
    )

    matched_categories: list[str] = []
    for row in category_rows:
        category = row[0] if isinstance(row, tuple) else getattr(row, "category", None)
        if not isinstance(category, str):
            continue
        category_clean = category.strip()
        if not category_clean:
            continue

        category_lower = category_clean.lower()
        has_boundary_match = re.search(rf"\b{re.escape(category_lower)}\b", normalized_query)
        if has_boundary_match or category_lower in normalized_query:
            matched_categories.append(category_clean)

    if not matched_categories:
        return None

    return max(matched_categories, key=len)

