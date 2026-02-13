from typing import Annotated, Any, Optional

from pydantic import BaseModel, Field, StringConstraints, field_validator

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class CourseSyncInput(BaseModel):
    id: NonEmptyStr
    title: NonEmptyStr
    description: NonEmptyStr
    price: float = Field(ge=0)
    category: NonEmptyStr
    is_active: bool = True

    @field_validator("id", mode="before")
    @classmethod
    def normalize_id(cls, value: Any) -> str:
        if value is None:
            raise ValueError("id is required")
        return str(value).strip()


class SearchRequest(BaseModel):
    query: NonEmptyStr
    limit: int = Field(default=5, ge=1, le=50)
    max_price: Optional[float] = Field(default=None, ge=0)
    category: Optional[NonEmptyStr] = None


class SearchResult(BaseModel):
    id: str
    score: float


class UpstreamSyncResponse(BaseModel):
    status: str
    pages_fetched: int
    records_fetched: int
    created: int
    updated: int
    failed: int
    duration_ms: float

