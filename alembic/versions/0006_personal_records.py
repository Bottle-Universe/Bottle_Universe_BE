"""Personal records: per-user collection (favorite / tasted) and scan history.

flavor_model_id from the target spec is left out until flavor_models exists.
"""
from alembic import op

revision = "0006_personal_records"
down_revision = "0005_export_dataset"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE user_products (
            user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            product_id TEXT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
            is_favorite BOOLEAN NOT NULL DEFAULT FALSE,
            tasted_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT pk_user_products PRIMARY KEY (user_id, product_id),
            CONSTRAINT ck_user_products_state CHECK (is_favorite OR tasted_at IS NOT NULL)
        )
    """)
    op.execute("CREATE INDEX ix_user_products_user_updated ON user_products (user_id, updated_at DESC, product_id)")
    op.execute("CREATE INDEX ix_user_products_user_tasted ON user_products (user_id, tasted_at DESC, product_id) "
               "WHERE tasted_at IS NOT NULL")
    op.execute("CREATE INDEX ix_user_products_product ON user_products (product_id)")

    op.execute("""
        CREATE TABLE scan_histories (
            id UUID NOT NULL,
            user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            matched_product_id TEXT NULL REFERENCES products(id) ON DELETE RESTRICT,
            result_status VARCHAR(20) NOT NULL,
            extraction JSONB NOT NULL DEFAULT '{}'::jsonb,
            candidates JSONB NOT NULL DEFAULT '[]'::jsonb,
            match_score NUMERIC(12,6) NULL,
            extraction_confidence NUMERIC(5,4) NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT pk_scan_histories PRIMARY KEY (id),
            CONSTRAINT ck_scan_histories_status CHECK (
                result_status IN ('HIT','AMBIGUOUS','LOW_CONFIDENCE','ENRICHED','MISS')),
            CONSTRAINT ck_scan_histories_extraction CHECK (jsonb_typeof(extraction) = 'object'),
            CONSTRAINT ck_scan_histories_candidates CHECK (
                jsonb_typeof(candidates) = 'array' AND jsonb_array_length(candidates) <= 10),
            CONSTRAINT ck_scan_histories_score CHECK (
                match_score IS NULL OR (match_score >= 0 AND match_score < 1000000)),
            CONSTRAINT ck_scan_histories_confidence CHECK (
                extraction_confidence IS NULL OR extraction_confidence BETWEEN 0 AND 1)
        )
    """)
    op.execute("CREATE INDEX ix_scan_histories_user_created ON scan_histories (user_id, created_at DESC, id DESC)")
    op.execute("CREATE INDEX ix_scan_histories_product ON scan_histories (matched_product_id)")


def downgrade():
    op.execute("DROP TABLE scan_histories")
    op.execute("DROP TABLE user_products")
