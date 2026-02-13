from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import Boolean, Float, Index, String, create_engine, text as sql_text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from app.config import DATABASE_URL, EMBEDDING_DIM
from app.logging_utils import log_event

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


class CourseIndex(Base):
    __tablename__ = "courses_index"

    external_id: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    price: Mapped[float] = mapped_column(Float, nullable=True)
    category: Mapped[str] = mapped_column(String, nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    text_content: Mapped[str] = mapped_column(String)
    embedding = mapped_column(Vector(EMBEDDING_DIM))

    __table_args__ = (
        Index(
            "hnsw_index",
            embedding,
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


def migrate_external_id_to_string_if_needed() -> None:
    inspect_sql = sql_text(
        """
        SELECT data_type
        FROM information_schema.columns
        WHERE table_name = 'courses_index' AND column_name = 'external_id'
        """
    )
    with engine.connect() as conn:
        column_type = conn.execute(inspect_sql).scalar()
    if column_type is None:
        return

    normalized = str(column_type).lower()
    if normalized in {"integer", "bigint", "smallint"}:
        with engine.begin() as conn:
            conn.execute(
                sql_text(
                    """
                    ALTER TABLE courses_index
                    ALTER COLUMN external_id TYPE VARCHAR
                    USING external_id::text
                    """
                )
            )
        log_event("info", "external_id_migrated_to_string")


def init_db() -> None:
    with engine.begin() as conn:
        conn.execute(sql_text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=engine)
    migrate_external_id_to_string_if_needed()


def upsert_course_index(
    db: Session,
    external_id: str,
    text_content: str,
    price: float,
    category: str,
    is_active: bool,
    embedding: Any,
) -> str:
    existing_course = db.query(CourseIndex).filter(CourseIndex.external_id == external_id).first()
    if existing_course:
        existing_course.text_content = text_content
        existing_course.price = price
        existing_course.category = category
        existing_course.is_active = is_active
        existing_course.embedding = embedding
        return "updated"

    new_course = CourseIndex(
        external_id=external_id,
        text_content=text_content,
        price=price,
        category=category,
        is_active=is_active,
        embedding=embedding,
    )
    db.add(new_course)
    return "created"

