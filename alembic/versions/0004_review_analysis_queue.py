"""Make the long-review analysis queue schedule retries and reclaim stale work."""
from alembic import op

revision = "0004_review_analysis_queue"
down_revision = "0003_reviews"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE product_reviews RENAME COLUMN analysis_requested_at TO analysis_available_at;
    DROP INDEX ix_product_reviews_analysis_queue;
    CREATE INDEX ix_product_reviews_analysis_queue ON product_reviews(analysis_available_at)
        WHERE analysis_status IN ('pending','processing','failed') AND analysis_available_at IS NOT NULL;
    """)


def downgrade():
    op.execute("""
    DROP INDEX ix_product_reviews_analysis_queue;
    ALTER TABLE product_reviews RENAME COLUMN analysis_available_at TO analysis_requested_at;
    CREATE INDEX ix_product_reviews_analysis_queue ON product_reviews(analysis_status, analysis_requested_at)
        WHERE analysis_status IN ('pending','failed');
    """)
