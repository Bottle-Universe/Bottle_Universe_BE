"""Index for the dogam country product list (country, name order, active products only)."""
from alembic import op

revision = "0007_products_country_name"
down_revision = "0006_personal_records"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE INDEX ix_products_country_name ON products (country, name, id) WHERE is_active")


def downgrade():
    op.execute("DROP INDEX ix_products_country_name")
