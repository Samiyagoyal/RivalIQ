from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from typing import List, Optional
import json

from database import get_db
from models import Competitor, Source, Theme, ActionItem
from schemas import CompetitorCreate, CompetitorOut

router = APIRouter(prefix="/api/competitors", tags=["competitors"])


def _questions_list(comp: Competitor) -> Optional[List[str]]:
    raw = getattr(comp, "key_questions", None)
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
    except Exception:
        pass
    return [q.strip() for q in str(raw).split("\n") if q.strip()] or None


def _comp_out(
    c: Competitor,
    *,
    source_count: int = 0,
    theme_count: int = 0,
    action_count: int = 0,
) -> CompetitorOut:
    return CompetitorOut(
        id=c.id,
        name=c.name,
        url=c.url,
        sector=c.sector,
        description=c.description,
        focus_area=getattr(c, "focus_area", None),
        our_angle=getattr(c, "our_angle", None),
        key_questions=_questions_list(c),
        created_at=c.created_at,
        source_count=source_count,
        theme_count=theme_count,
        action_count=action_count,
    )


@router.get("", response_model=List[CompetitorOut])
async def list_competitors(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Competitor).order_by(Competitor.created_at.desc()))
    competitors = result.scalars().all()

    out = []
    for c in competitors:
        src_count = (await db.execute(
            select(func.count(Source.id)).where(Source.competitor_id == c.id)
        )).scalar() or 0
        theme_count = (await db.execute(
            select(func.count(Theme.id)).where(Theme.competitor_id == c.id)
        )).scalar() or 0
        action_count = (await db.execute(
            select(func.count(ActionItem.id)).where(ActionItem.competitor_id == c.id)
        )).scalar() or 0
        out.append(_comp_out(
            c, source_count=src_count, theme_count=theme_count, action_count=action_count
        ))
    return out


@router.post("", response_model=CompetitorOut)
async def create_competitor(data: CompetitorCreate, db: AsyncSession = Depends(get_db)):
    if not data.name or not data.name.strip():
        raise HTTPException(status_code=400, detail="Competitor name is required")
    kq = None
    if data.key_questions:
        kq = json.dumps(data.key_questions)
    comp = Competitor(
        name=data.name.strip(),
        url=data.url,
        sector=data.sector,
        description=data.description,
        focus_area=(data.focus_area or "").strip() or None,
        our_angle=(data.our_angle or "").strip() or None,
        key_questions=kq,
    )
    db.add(comp)
    await db.commit()
    await db.refresh(comp)
    return _comp_out(comp)


@router.get("/{competitor_id}", response_model=CompetitorOut)
async def get_competitor(competitor_id: int, db: AsyncSession = Depends(get_db)):
    comp = await db.get(Competitor, competitor_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Competitor not found")

    src_count = (await db.execute(
        select(func.count(Source.id)).where(Source.competitor_id == comp.id)
    )).scalar() or 0
    theme_count = (await db.execute(
        select(func.count(Theme.id)).where(Theme.competitor_id == comp.id)
    )).scalar() or 0
    action_count = (await db.execute(
        select(func.count(ActionItem.id)).where(ActionItem.competitor_id == comp.id)
    )).scalar() or 0

    return _comp_out(
        comp, source_count=src_count, theme_count=theme_count, action_count=action_count
    )


@router.delete("/{competitor_id}")
async def delete_competitor(competitor_id: int, db: AsyncSession = Depends(get_db)):
    comp = await db.get(Competitor, competitor_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Competitor not found")
    await db.delete(comp)
    await db.commit()
    return {"status": "deleted"}
