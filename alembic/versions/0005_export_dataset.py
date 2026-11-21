"""Adopt the export dataset: file-based flavor axis names, product detail columns, external reviews."""
from alembic import op

revision = "0005_export_dataset"
down_revision = "0004_review_analysis_queue"
branch_labels = None
depends_on = None

# old axis column -> export file axis name (order of the 15 axes is unchanged)
RENAMES = (
    ("sweetness", "sweet"),
    ("alcohol_burn", "alcohol"),
    ("nutty_roast", "nutty_roasted"),
    ("woody_vanilla", "oak_vanilla"),
    ("yeasty_earthy", "yeast_earthy"),
    ("peaty_smoky", "peat_smoky"),
)


def _rename_axes(pairs):
    for old, new in pairs:
        op.execute(f"ALTER TABLE flavor_observations RENAME COLUMN {old} TO {new}")
        op.execute(f"ALTER TABLE flavor_observations RENAME CONSTRAINT ck_flavor_observations_{old} "
                   f"TO ck_flavor_observations_{new}")


def upgrade():
    _rename_axes(RENAMES)
    op.execute("""
    ALTER TABLE products
        ADD COLUMN name_orig TEXT,
        ADD COLUMN style_orig TEXT NOT NULL DEFAULT '',
        ADD COLUMN vintage SMALLINT,
        ADD COLUMN wine_key TEXT,
        ADD COLUMN abv_estimated BOOLEAN NOT NULL DEFAULT FALSE,
        ADD COLUMN image_url TEXT,
        ADD COLUMN image_source TEXT,
        ADD CONSTRAINT ck_products_vintage CHECK (vintage IS NULL OR vintage BETWEEN 1800 AND 2100);

    CREATE TABLE external_reviews (
        id TEXT PRIMARY KEY,
        product_id TEXT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        source TEXT NOT NULL,
        text_type VARCHAR(16) NOT NULL,
        lang VARCHAR(8) NOT NULL DEFAULT 'en',
        body TEXT NOT NULL,
        source_url TEXT,
        source_rating NUMERIC(6,2),
        imported_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT ck_external_reviews_required CHECK (btrim(id) <> '' AND btrim(source) <> '' AND btrim(body) <> ''),
        CONSTRAINT ck_external_reviews_text_type CHECK (text_type IN ('expert_review','user_review'))
    );
    CREATE INDEX ix_external_reviews_product ON external_reviews(product_id, text_type);

    ALTER TABLE flavor_observations
        ADD COLUMN external_review_id TEXT REFERENCES external_reviews(id) ON DELETE CASCADE,
        ADD CONSTRAINT uq_flavor_observations_external_review UNIQUE (external_review_id),
        DROP CONSTRAINT ck_flavor_observations_source,
        ADD CONSTRAINT ck_flavor_observations_source CHECK (
            source_type IN ('short_review','long_review_llm','product_ai','external_review')),
        ADD CONSTRAINT ck_flavor_observations_external CHECK (
            (source_type <> 'external_review' OR external_review_id IS NOT NULL) AND
            (external_review_id IS NULL OR source_type IN ('external_review','product_ai')));
    """)


def downgrade():
    op.execute("""
    DELETE FROM flavor_observations WHERE source_type = 'external_review';
    ALTER TABLE flavor_observations
        DROP CONSTRAINT ck_flavor_observations_external,
        DROP CONSTRAINT ck_flavor_observations_source,
        ADD CONSTRAINT ck_flavor_observations_source CHECK (source_type IN ('short_review','long_review_llm','product_ai')),
        DROP CONSTRAINT uq_flavor_observations_external_review,
        DROP COLUMN external_review_id;
    DROP TABLE external_reviews;
    ALTER TABLE products
        DROP CONSTRAINT ck_products_vintage,
        DROP COLUMN image_source,
        DROP COLUMN image_url,
        DROP COLUMN abv_estimated,
        DROP COLUMN wine_key,
        DROP COLUMN vintage,
        DROP COLUMN style_orig,
        DROP COLUMN name_orig;
    """)
    _rename_axes([(new, old) for old, new in RENAMES])
