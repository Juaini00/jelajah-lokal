
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import get_db
from app.deps import require_content_token
from app.schemas import Data, PublicArticleDetail, PublicArticleList, PublicCategoryList, PublicSearch, PublicSitemapList, PublicTagList
from app.services import content, search
from app.services.embeddings import Embedder, get_embedder

router = APIRouter(prefix='/api/public', dependencies=[Depends(require_content_token)])


@router.get('/articles', response_model=PublicArticleList)
async def list_articles(
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1, le=1000),
    pageSize: int = Query(9, ge=1, le=12),
    category: str | None = Query(None, max_length=120),
    tag: str | None = Query(None, max_length=60),
    featured: bool | None = Query(None),
):
    return await content.public_list_articles(db, page=page, page_size=pageSize, category_slug=category, tag_slug=tag, featured=featured)


@router.get('/articles/{slug}', response_model=Data[PublicArticleDetail])
async def article_detail(slug: str, db: AsyncSession = Depends(get_db)):
    detail = await content.public_article_detail(db, slug)
    return Data(data=detail)


@router.get('/categories', response_model=PublicCategoryList)
async def categories(db: AsyncSession = Depends(get_db)):
    return await content.public_categories(db)


@router.get('/tags', response_model=PublicTagList)
async def tags(db: AsyncSession = Depends(get_db)):
    return await content.public_tags(db)


@router.get('/sitemap-entries', response_model=PublicSitemapList)
async def sitemap(db: AsyncSession = Depends(get_db)):
    return await content.public_sitemap(db)


@router.get('/search', response_model=PublicSearch)
async def search_guides(
    q: Annotated[str, Query(max_length=400)],
    x_visitor_key: Annotated[str | None, Header(pattern=r'^[0-9a-f]{64}$')] = None,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
    embedder: Embedder | None = Depends(get_embedder),
):
    if x_visitor_key:
        await search.limit_visitor(settings, x_visitor_key)
    return await search.search(db, settings, embedder, q)
