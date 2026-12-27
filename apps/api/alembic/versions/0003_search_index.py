"""Search index: article sections with full-text and vector columns

Additive only: the previous release keeps working after this migration, so it can run before the API deploy.
Needs the pgvector and pg_trgm extensions; both are available on Neon and in the pgvector Docker image.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-27

"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import TSVECTOR

from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


class Vector(sa.types.UserDefinedType):
    cache_ok = True

    def get_col_spec(self, **_kw) -> str:
        return 'vector(768)'


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS vector')
    op.execute('CREATE EXTENSION IF NOT EXISTS pg_trgm')
    op.create_table(
        'search_chunks',
        sa.Column('id', sa.UUID(), primary_key=True),
        sa.Column('article_id', sa.UUID(), sa.ForeignKey('articles.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('snapshot_id', sa.UUID(), sa.ForeignKey('published_snapshots.id', ondelete='CASCADE'), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(120), nullable=False),
        sa.Column('heading', sa.Text(), nullable=False),
        sa.Column('anchor', sa.String(80), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('content_hash', sa.String(64), nullable=False),
        sa.Column('tsv', TSVECTOR(), sa.Computed("setweight(to_tsvector('indonesian', title || ' ' || heading), 'A') || to_tsvector('indonesian', text)", persisted=True), nullable=False),
        sa.Column('embedding', Vector()),
        sa.Column('model', sa.String(120)),
        sa.Column('dimensions', sa.Integer()),
        sa.UniqueConstraint('snapshot_id', 'position'),
        sa.CheckConstraint('(embedding IS NULL) = (model IS NULL) AND (embedding IS NULL) = (dimensions IS NULL)'),
    )
    op.create_table(
        'search_index_states',
        sa.Column('snapshot_id', sa.UUID(), sa.ForeignKey('published_snapshots.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('model', sa.String(120)),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('error_code', sa.String(60)),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('pending','ready','failed')"),
    )
    op.create_table(
        'search_query_cache',
        sa.Column('key', sa.String(64), primary_key=True),
        sa.Column('embedding', Vector(), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False, index=True),
    )
    op.create_table(
        'request_throttles',
        sa.Column('key', sa.String(64), primary_key=True),
        sa.Column('hits', sa.Integer(), nullable=False),
        sa.Column('window_started_at', sa.DateTime(timezone=True), nullable=False, index=True),
    )


def downgrade() -> None:
    # The extensions stay: another application in the same database may use them.
    for table in ('request_throttles', 'search_query_cache', 'search_index_states', 'search_chunks'):
        op.drop_table(table)
