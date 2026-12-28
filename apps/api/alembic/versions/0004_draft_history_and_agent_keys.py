"""Draft history, activity log and MCP keys per agent

Additive only: the previous release keeps working after this migration, so it can run before the API deploy. History
starts with the first change made by the new release; the content before that change is then kept as its baseline.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-28

"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'draft_events',
        sa.Column('id', UUID(), primary_key=True),
        sa.Column('article_id', UUID(), sa.ForeignKey('articles.id', ondelete='SET NULL'), index=True),
        sa.Column('article_title', sa.String(120), nullable=False),
        sa.Column('principal_id', UUID(), sa.ForeignKey('principals.id', ondelete='RESTRICT')),
        sa.Column('action', sa.String(20), nullable=False),
        sa.Column('revision', sa.Integer(), nullable=False),
        sa.Column('autosave', sa.Boolean(), nullable=False),
        sa.Column('fields', JSONB(), nullable=False),
        sa.Column('restored_from', sa.Integer()),
        sa.Column('draft', JSONB()),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, index=True),
        sa.CheckConstraint("action IN ('baseline','created','saved','metadata_applied','restored','published','unpublished','deleted')"),
    )
    op.create_index('draft_events_version', 'draft_events', ['article_id', 'revision'], unique=True, postgresql_where=sa.text('draft IS NOT NULL'))
    op.create_table(
        'mcp_keys',
        sa.Column('id', UUID(), primary_key=True),
        sa.Column('principal_id', UUID(), sa.ForeignKey('principals.id', ondelete='RESTRICT'), nullable=False, index=True),
        sa.Column('key_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('hint', sa.String(4), nullable=False),
        sa.Column('created_by', UUID(), sa.ForeignKey('principals.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_used_at', sa.DateTime(timezone=True)),
        sa.Column('revoked_at', sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    op.drop_table('mcp_keys')
    op.drop_table('draft_events')
