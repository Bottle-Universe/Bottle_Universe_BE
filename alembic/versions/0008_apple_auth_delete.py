"""Add provider_refresh_token on social_accounts for Apple Sign-In token revocation.

All user-owned foreign keys already use ON DELETE CASCADE in earlier migrations:
- 0001_auth: social_accounts.user_id, email_verifications.user_id, refresh_sessions.user_id
- 0003_reviews: product_reviews.user_id, flavor_observations.(review_id, product_id) -> product_reviews
- 0006_personal_records: user_products.user_id, scan_histories.user_id
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0008_apple_auth_delete"
down_revision = "0007_products_country_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "social_accounts",
        sa.Column("provider_refresh_token", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    # Note: dropping provider_refresh_token removes stored Apple refresh tokens;
    # after a downgrade/re-upgrade, existing Apple users must sign in again before /auth/revoke can run.
    op.drop_column("social_accounts", "provider_refresh_token")
