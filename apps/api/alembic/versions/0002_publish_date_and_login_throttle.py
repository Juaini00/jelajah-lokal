"""First publication date and login throttle

Additive only: the previous release keeps working after this migration, so it can run before the API deploy.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-27

"""

import sqlalchemy as sa
from alembic import op

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('articles', sa.Column('first_published_at', sa.DateTime(timezone=True)))
    # Earlier publishes deleted the snapshot they replaced, so this is the oldest date still known, not always the real first one.
    op.execute(
        'UPDATE articles SET first_published_at = s.first_at '
        'FROM (SELECT article_id, min(published_at) AS first_at FROM published_snapshots GROUP BY article_id) s '
        'WHERE s.article_id = articles.id'
    )
    op.create_table(
        'login_throttles',
        sa.Column('key', sa.String(64), primary_key=True),
        sa.Column('failures', sa.Integer(), nullable=False),
        sa.Column('window_started_at', sa.DateTime(timezone=True), nullable=False, index=True),
    )


def downgrade() -> None:
    op.drop_table('login_throttles')
    op.drop_column('articles', 'first_published_at')
