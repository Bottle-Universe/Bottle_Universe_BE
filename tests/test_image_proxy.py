"""No network calls: image proxy allowlist, opt-in, size/content safeguards."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from bottleuniverse.products import image_proxy

GOOD_URL = "https://www.connosr.com/image/2/360/720/2/images/products/ardbeg-10-year-old-1731.jpg"


class DB:
    def __init__(self, product):
        self.product = product

    def get(self, model, product_id):
        return self.product if product_id == self.product.id else None


class FakeStream:
    status_code = 200
    headers = {"Content-Type": "image/jpeg", "Content-Length": "4"}

    def __init__(self, body=b"jpeg", *, status=200, headers=None):
        self.body = body
        self.status_code = status
        if headers is not None:
            self.headers = headers

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_bytes(self, chunk_size=65536):
        yield self.body


class FakeClient:
    def __init__(self, stream):
        self.response = stream
        self.urls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def stream(self, method, url, headers):
        self.urls.append(url)
        assert method == "GET"
        return self.response


@pytest.mark.parametrize("url", [
    "http://www.connosr.com/image/test.jpg",
    "https://www.connosr.com.evil.example/image/test.jpg",
    "https://127.0.0.1/image/test.jpg",
    "https://www.connosr.com:444/image/test.jpg",
    "https://www.connosr.com@localhost/image/test.jpg",
    "https://www.connosr.com/private/test.jpg",
    "https://www.connosr.com/image/test.svg",
    "https://www.connosr.com/image/test.jpg?other=1",
    "https://www.connosr.com/image/test.jpg#fragment",
    None,
])
def test_image_proxy_rejects_unapproved_url(url):
    assert image_proxy.is_approved_image_url(url) is False


def test_image_proxy_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("PRODUCT_IMAGE_PROXY_ENABLED", raising=False)
    product = SimpleNamespace(id="w1", image_url=GOOD_URL, is_active=True)
    assert image_proxy.proxy_path(product) is None
    with pytest.raises(HTTPException) as error:
        image_proxy.image_response(DB(product), "w1")
    assert error.value.status_code == 404


def test_image_proxy_serves_only_allowlisted_images(monkeypatch):
    monkeypatch.setenv("PRODUCT_IMAGE_PROXY_ENABLED", "true")
    product = SimpleNamespace(id="w1", image_url=GOOD_URL, is_active=True)
    assert image_proxy.proxy_path(product) == "/v1/products/w1/image"
    assert image_proxy.is_approved_image_url(GOOD_URL)

    fake = FakeClient(FakeStream())
    monkeypatch.setattr(image_proxy.httpx, "Client", lambda **kwargs: fake)
    response = image_proxy.image_response(DB(product), "w1")
    assert response.body == b"jpeg"
    assert response.media_type == "image/jpeg"
    assert response.headers["cache-control"] == "public, max-age=3600"
    assert fake.urls == [GOOD_URL]

    product.is_active = False
    with pytest.raises(HTTPException):
        image_proxy.image_response(DB(product), "w1")
    product.is_active = True
    product.image_url = "https://localhost/image/test.jpg"
    assert image_proxy.proxy_path(product) is None
    with pytest.raises(HTTPException):
        image_proxy.image_response(DB(product), "w1")
    assert fake.urls == [GOOD_URL]


@pytest.mark.parametrize("stream", [
    FakeStream(body=b"a" * (2 * 1024 * 1024 + 1)),
    FakeStream(body=b"image", headers={"Content-Type": "text/html"}),
    FakeStream(body=b"image", status=302),
    FakeStream(body=b"", headers={"Content-Type": "image/jpeg", "Content-Length": "0"}),
    FakeStream(body=b"image", headers={"Content-Type": "image/jpeg", "Content-Length": "999999999"}),
])
def test_image_proxy_rejects_non_images_redirects_and_oversized_content(monkeypatch, stream):
    monkeypatch.setenv("PRODUCT_IMAGE_PROXY_ENABLED", "1")
    product = SimpleNamespace(id="w1", image_url=GOOD_URL, is_active=True)
    monkeypatch.setattr(image_proxy.httpx, "Client", lambda **kwargs: FakeClient(stream))
    with pytest.raises(HTTPException) as exc:
        image_proxy.image_response(DB(product), "w1")
    assert exc.value.status_code == 404
