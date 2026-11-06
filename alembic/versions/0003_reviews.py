"""Add user reviews and per-source flavor observations."""
from alembic import op

revision = "0003_reviews"
down_revision = "0002_products"
branch_labels = None
depends_on = None

# Frozen copy of bottleuniverse/flavor/axes.py AXES at the time of this revision.
AXES = (
    "sweetness", "acidity", "umami", "tannin", "body",
    "carbonation", "alcohol_burn", "finish", "fruity", "floral_herbal",
    "nutty_roast", "woody_vanilla", "spicy", "yeasty_earthy", "peaty_smoky",
)


def upgrade():
    axis_columns = ",\n        ".join(f"{axis} SMALLINT" for axis in AXES)
    axis_checks = ",\n        ".join(
        f"CONSTRAINT ck_flavor_observations_{axis} CHECK ({axis} IS NULL OR {axis} BETWEEN 0 AND 10)" for axis in AXES
    )
    op.execute(f"""
    CREATE TABLE product_reviews (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
        review_type VARCHAR(8) NOT NULL,
        body TEXT,
        content_version INTEGER NOT NULL DEFAULT 1,
        analysis_status VARCHAR(16) NOT NULL,
        analysis_attempts INTEGER NOT NULL DEFAULT 0,
        analysis_error_code TEXT,
        analysis_requested_at TIMESTAMPTZ,
        analyzed_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_product_reviews_user_product UNIQUE (user_id, product_id),
        CONSTRAINT uq_product_reviews_id_product UNIQUE (id, product_id),
        CONSTRAINT ck_product_reviews_type CHECK (review_type IN ('short','long')),
        CONSTRAINT ck_product_reviews_analysis_status CHECK (analysis_status IN
            ('not_required','pending','processing','succeeded','no_flavor','failed')),
        CONSTRAINT ck_product_reviews_shape CHECK (
            (review_type = 'short' AND body IS NULL AND analysis_status = 'not_required') OR
            (review_type = 'long' AND body IS NOT NULL AND length(trim(body)) > 0 AND analysis_status <> 'not_required')),
        CONSTRAINT ck_product_reviews_counters CHECK (content_version >= 1 AND analysis_attempts >= 0)
    );
    CREATE INDEX ix_product_reviews_product_created ON product_reviews(product_id, created_at DESC, id DESC);
    CREATE INDEX ix_product_reviews_user_created ON product_reviews(user_id, created_at DESC, id DESC);
    CREATE INDEX ix_product_reviews_analysis_queue ON product_reviews(analysis_status, analysis_requested_at)
        WHERE analysis_status IN ('pending','failed');

    CREATE TABLE flavor_observations (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        source_type VARCHAR(20) NOT NULL,
        review_id UUID,
        source_key TEXT,
        {axis_columns},
        review_content_version INTEGER,
        model_name TEXT,
        prompt_version TEXT,
        input_hash VARCHAR(64),
        evidence JSONB NOT NULL DEFAULT '{{}}',
        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT fk_flavor_observations_review FOREIGN KEY (review_id, product_id)
            REFERENCES product_reviews(id, product_id) ON DELETE CASCADE,
        CONSTRAINT uq_flavor_observations_review UNIQUE (review_id),
        CONSTRAINT ck_flavor_observations_source CHECK (source_type IN ('short_review','long_review_llm','product_ai')),
        CONSTRAINT ck_flavor_observations_owner CHECK (
            (source_type IN ('short_review','long_review_llm')) = (review_id IS NOT NULL) AND
            (source_type = 'product_ai') = (source_key IS NOT NULL)),
        CONSTRAINT ck_flavor_observations_provenance CHECK (
            source_type = 'short_review' OR (model_name IS NOT NULL AND prompt_version IS NOT NULL)),
        CONSTRAINT ck_flavor_observations_review_version CHECK (
            (source_type = 'long_review_llm') = (review_content_version IS NOT NULL)),
        CONSTRAINT ck_flavor_observations_evidence CHECK (jsonb_typeof(evidence) = 'object'),
        {axis_checks},
        CONSTRAINT ck_flavor_observations_any_score CHECK (num_nonnulls({", ".join(AXES)}) >= 1)
    );
    CREATE INDEX ix_flavor_observations_product ON flavor_observations(product_id, source_type);
    CREATE UNIQUE INDEX uq_flavor_observations_product_ai ON flavor_observations(product_id, source_key)
        WHERE source_type = 'product_ai';
    """)


def downgrade():
    op.execute("""
    DROP TABLE flavor_observations;
    DROP TABLE product_reviews;
    """)
