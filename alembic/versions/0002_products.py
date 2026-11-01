"""Add catalog, provenance and global document frequencies."""
from alembic import op

revision = "0002_products"
down_revision = "0001_auth"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE products (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, brand TEXT NOT NULL DEFAULT '',
        category VARCHAR(20) NOT NULL, variety TEXT NOT NULL DEFAULT '',
        abv NUMERIC(5,2), price_usd NUMERIC(12,2), rating NUMERIC(8,3), rating_scale_max NUMERIC(8,3),
        country TEXT NOT NULL DEFAULT '', region TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
        attributes JSONB NOT NULL DEFAULT '{}', source TEXT NOT NULL,
        search_text TEXT NOT NULL DEFAULT '', doc_tokens TEXT[] NOT NULL DEFAULT '{}',
        search_tokens TEXT[] NOT NULL DEFAULT '{}', search_doc TSVECTOR NOT NULL DEFAULT '',
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT ck_products_required CHECK (btrim(id) <> '' AND btrim(name) <> '' AND btrim(source) <> ''),
        CONSTRAINT ck_products_category CHECK (category IN ('위스키','와인','맥주','사케')),
        CONSTRAINT ck_products_abv CHECK (abv IS NULL OR abv BETWEEN 0 AND 100),
        CONSTRAINT ck_products_price CHECK (price_usd IS NULL OR (price_usd >= 0 AND price_usd < 'Infinity'::numeric)),
        CONSTRAINT ck_products_rating CHECK ((rating IS NULL) = (rating_scale_max IS NULL) AND
            (rating IS NULL OR (rating >= 0 AND rating_scale_max > 0 AND rating_scale_max < 'Infinity'::numeric AND rating <= rating_scale_max))),
        CONSTRAINT ck_products_attributes CHECK (jsonb_typeof(attributes) = 'object'),
        CONSTRAINT ck_products_tokens CHECK (array_position(doc_tokens,NULL) IS NULL AND array_position(search_tokens,NULL) IS NULL)
    );
    CREATE FUNCTION catalog_search_document() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN NEW.search_doc := to_tsvector('simple', NEW.search_text); RETURN NEW; END $$;
    CREATE TRIGGER products_search_document BEFORE INSERT OR UPDATE OF search_text ON products
        FOR EACH ROW EXECUTE FUNCTION catalog_search_document();
    CREATE INDEX ix_products_search_doc ON products USING gin(search_doc);
    CREATE INDEX ix_products_search_tokens ON products USING gin(search_tokens);
    CREATE INDEX ix_products_category_id ON products(category,id) WHERE is_active;
    CREATE INDEX ix_products_country_id ON products(country,id) WHERE is_active;
    CREATE TABLE product_sources (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(), product_id TEXT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        source_name TEXT NOT NULL, source_key TEXT NOT NULL, source_url TEXT,
        fetched_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        content_hash VARCHAR(64) NOT NULL, confidence NUMERIC(5,4),
        review_status VARCHAR(16) NOT NULL DEFAULT 'unreviewed', attributes JSONB NOT NULL DEFAULT '{}',
        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_product_sources_identity UNIQUE(source_name,source_key),
        CONSTRAINT ck_product_sources_required CHECK (btrim(source_name) <> '' AND btrim(source_key) <> ''),
        CONSTRAINT ck_product_sources_hash CHECK (content_hash ~ '^[0-9a-f]{64}$'),
        CONSTRAINT ck_product_sources_confidence CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
        CONSTRAINT ck_product_sources_status CHECK (review_status IN ('unreviewed','approved','rejected')),
        CONSTRAINT ck_product_sources_attributes CHECK (jsonb_typeof(attributes) = 'object')
    );
    CREATE INDEX ix_product_sources_product ON product_sources(product_id);
    CREATE INDEX ix_product_sources_review ON product_sources(review_status,fetched_at DESC,id DESC);
    CREATE MATERIALIZED VIEW product_term_stats AS
        SELECT ''::text AS token, 0::bigint AS document_frequency, count(*)::bigint AS corpus_size FROM products WHERE is_active
        UNION ALL
        SELECT term, count(*)::bigint, NULL::bigint FROM products
        CROSS JOIN LATERAL (SELECT DISTINCT unnest(doc_tokens) AS term) AS terms
        WHERE is_active AND term <> '' GROUP BY term;
    CREATE UNIQUE INDEX ix_product_term_stats_token ON product_term_stats(token);
    """)


def downgrade():
    op.execute("""
    DROP MATERIALIZED VIEW product_term_stats;
    DROP TABLE product_sources;
    DROP TABLE products;
    DROP FUNCTION catalog_search_document();
    """)
