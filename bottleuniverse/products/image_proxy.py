"""Opt-in, constrained proxy for product images from an approved provider.

The catalog stores external image URLs. Some providers reject browser hotlinks.
Never accept arbitrary user-supplied URLs: only resolve an existing product's
persisted URL and allow one explicitly approved HTTPS image host/path.
Disabled unless PRODUCT_IMAGE_PROXY_ENABLED=1.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, Response
from sqlalchemy.orm import Session

from .models import CatalogProduct

PROXY_HOSTS = frozenset({"www.connosr.com"})
MAX_IMAGE_BYTES = 2 * 1024 * 1024
VALID_CONTENT_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})


def enabled() -> bool:
    return os.getenv("PRODUCT_IMAGE_PROXY_ENABLED", "").lower() in {"1", "true"}


def is_approved_image_url(url: str | None) -> bool:
    if not url:
        return False
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https" and parsed.hostname in PROXY_HOSTS
            and parsed.port in (None, 443) and not parsed.username
            and not parsed.password and not parsed.query and not parsed.fragment
            and parsed.path.startswith("/image/")
            and parsed.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            and not any(ch.isspace() or ord(ch) < 32 for ch in parsed.path)
        )
    except ValueError:
        return False


def proxy_path(product: CatalogProduct) -> str | None:
    if not enabled() or not is_approved_image_url(product.image_url):
        return None
    from urllib.parse import quote
    return "/v1/products/" + quote(product.id, safe="") + "/image"


def image_response(db: Session, product_id: str) -> Response:
    if not enabled():
        raise HTTPException(status_code=404, detail={"code": "image_not_available"})
    product = db.get(CatalogProduct, product_id)
    # Do not leak private/inactive product details through this public endpoint.
    if product is None or not product.is_active or not is_approved_image_url(product.image_url):
        raise HTTPException(status_code=404, detail={"code": "image_not_available"})

    try:
        # Fixed HTTPS origin, provider-controlled path, no redirects or proxy env.
        # Bounded body and strict content-type prevent arbitrary file serving.
        with httpx.Client(timeout=httpx.Timeout(5.0, connect=2.0), follow_redirects=False,
                          trust_env=False) as client:
            with client.stream("GET", product.image_url, headers={"Accept": "image/jpeg,image/png,image/webp"}) as upstream:
                if upstream.status_code != 200:
                    raise HTTPException(status_code=404, detail={"code": "image_not_available"})
                mime = upstream.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if mime not in VALID_CONTENT_TYPES:
                    raise HTTPException(status_code=404, detail={"code": "image_not_available"})
                length = upstream.headers.get("Content-Length")
                if length is not None and (not length.isdigit() or int(length) > MAX_IMAGE_BYTES):
                    raise HTTPException(status_code=404, detail={"code": "image_not_available"})
                chunks = []
                count = 0
                for chunk in upstream.iter_bytes(chunk_size=65536):
                    count += len(chunk)
                    if count > MAX_IMAGE_BYTES:
                        raise HTTPException(status_code=404, detail={"code": "image_not_available"})
                    chunks.append(chunk)
                if not count:
                    raise HTTPException(status_code=404, detail={"code": "image_not_available"})
    except (httpx.RequestError, httpx.TimeoutException):
        raise HTTPException(status_code=404, detail={"code": "image_not_available"}) from None
    return Response(content=b"".join(chunks), media_type=mime,
                    headers={"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"})
