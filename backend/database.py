from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from config import DATABASE_URL

engine = create_async_engine(DATABASE_URL, echo=False)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db():
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db():
    async with engine.begin() as conn:
        from models import (
            Competitor, Source, Insight, Theme, ThemeInsight,
            ActionItem, Artifact, Report, EvaluationScore, PipelineRun,
        )
        await conn.run_sync(Base.metadata.create_all)

        # Lightweight SQLite column adds (idempotent)
        def _ensure_columns(sync_conn):
            try:
                insight_cols = {
                    row[1]
                    for row in sync_conn.exec_driver_sql("PRAGMA table_info(insights)").fetchall()
                }
                if "evidence_json" not in insight_cols:
                    sync_conn.exec_driver_sql(
                        "ALTER TABLE insights ADD COLUMN evidence_json TEXT"
                    )
            except Exception:
                pass
            try:
                comp_cols = {
                    row[1]
                    for row in sync_conn.exec_driver_sql(
                        "PRAGMA table_info(competitors)"
                    ).fetchall()
                }
                for col, decl in (
                    ("focus_area", "ALTER TABLE competitors ADD COLUMN focus_area VARCHAR(500)"),
                    ("our_angle", "ALTER TABLE competitors ADD COLUMN our_angle TEXT"),
                    ("key_questions", "ALTER TABLE competitors ADD COLUMN key_questions TEXT"),
                ):
                    if col not in comp_cols:
                        sync_conn.exec_driver_sql(decl)
            except Exception:
                pass

        await conn.run_sync(_ensure_columns)
