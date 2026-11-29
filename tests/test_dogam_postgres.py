"""Opt-in PostgreSQL integration for the dogam (country collection) and taste report APIs."""
import os
import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from bottleuniverse.api import app
from bottleuniverse.auth.config import AuthSettings, get_auth_settings
from bottleuniverse.auth.models import User
from bottleuniverse.auth.security import access_token
from bottleuniverse.database import get_db
from bottleuniverse.dogam import service as dogam_service
from bottleuniverse.dogam.countries import COUNTRIES, iso_for
from bottleuniverse.reviews.config import ReviewSettings, get_review_settings
from bottleuniverse.reviews.models import FlavorObservation

SETTINGS = AuthSettings(_env_file=None, app_env="development", email_backend="console",
                        email_verification_url="bottleuniverse://verify",
                        google_redirect_uris=None, kakao_redirect_uris=None, cors_allowed_origins=None)

PRODUCTS = [
    # id, name, category, country, abv, active
    ("s1", "Ardbeg 10", "위스키", "스코틀랜드", 46, True),
    ("s2", "Laphroaig 10", "위스키", "스코틀랜드", 40, True),
    ("s3", "Bowmore 12", "위스키", "영국", 40, True),
    ("s4", "Old Pulteney", "위스키", "잉글랜드", 40, False),
    ("u1", "Napa Cabernet", "와인", "미국", 14, True),
    ("u2", "Bud Light", "맥주", "미국", 4, True),
    ("k1", "Hite", "맥주", "대한민국", 4.5, True),
    ("i1", "Galilee Red", "와인", "IL", 13, True),
    ("x1", "Mystery Ale", "맥주", "아틀란티스", 5, True),
    ("e1", "No Country", "맥주", "", 5, True),
]


@pytest.fixture(scope="module")
def pg_sessions():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL for isolated PostgreSQL integration tests")
    admin = create_engine(url)
    schema = "bu_dogam_test_" + uuid.uuid4().hex
    with admin.begin() as db:
        db.execute(text("CREATE SCHEMA " + schema))
    engine = create_engine(url, connect_args={"options": "-csearch_path=" + schema})
    config = Config("alembic.ini")
    try:
        with engine.begin() as db:
            config.attributes["connection"] = db
            command.upgrade(config, "head")
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(text("DROP SCHEMA " + schema + " CASCADE"))
        admin.dispose()


@pytest.fixture
def client(pg_sessions):
    with pg_sessions.begin() as db:
        for table in ("flavor_observations", "scan_histories", "user_products", "products"):
            db.execute(text("DELETE FROM " + table))
        db.execute(text("DELETE FROM users"))
        for pid, name, category, country, abv, active in PRODUCTS:
            db.execute(text("INSERT INTO products(id,name,category,country,abv,source,is_active) "
                            "VALUES (:i,:n,:c,:co,:a,'test',:ac)"),
                       {"i": pid, "n": name, "c": category, "co": country, "a": abv, "ac": active})
    dogam_service.clear_cache()

    def override_db():
        with pg_sessions() as session:
            yield session

    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_auth_settings] = lambda: SETTINGS
    app.dependency_overrides[get_review_settings] = lambda: ReviewSettings(_env_file=None)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)
        dogam_service.clear_cache()


def make_user(pg_sessions, nickname):
    with pg_sessions.begin() as db:
        user = User(nickname=nickname, nickname_key=nickname.lower(), is_email_verified=True)
        db.add(user)
        db.flush()
        user_id = user.id
    return {"Authorization": "Bearer " + access_token(user_id, SETTINGS)[0]}


def taste(client, auth, product_id, when):
    res = client.put(f"/v1/users/me/products/{product_id}/tasted", json={"tasted_at": when}, headers=auth)
    assert res.status_code == 200, res.text


def add_flavor(pg_sessions, product_id, **scores):
    with pg_sessions.begin() as db:
        db.add(FlavorObservation(id=uuid.uuid4(), product_id=product_id, source_type="product_ai",
                                 source_key="test", model_name="test", prompt_version="t", evidence={}, **scores))


def country(body, iso):
    return next(c for c in body["countries"] if c["iso"] == iso)


# ── 국가 코드 ─────────────────────────────────────────────────────────────
def test_iso_mapping():
    assert iso_for("스코틀랜드") == iso_for("영국") == iso_for("잉글랜드") == "826"
    assert iso_for("미국") == "840" and iso_for("IL") == iso_for("이스라엘") == "376"
    assert iso_for(" kr ") == "410"
    assert iso_for("아틀란티스") is None and iso_for("") is None and iso_for(None) is None
    assert all(len(c.iso) == 3 and len(c.code) == 2 for c in COUNTRIES.values())


# ── 도감 요약 ─────────────────────────────────────────────────────────────
def test_countries_summary_anonymous(client):
    body = client.get("/v1/dogam/countries").json()
    assert [c["iso"] for c in body["countries"]] == ["826", "840", "376", "410"]  # 많은 순, 동률은 코드순
    uk = country(body, "826")
    assert uk["total"] == 3 and uk["categories"] == {"위스키": 3}  # 비활성(s4) 제외, 스코틀랜드+영국 합침
    assert uk["name_ko"] == "영국" and uk["code"] == "GB" and uk["tasted"] is None
    assert country(body, "840")["categories"] == {"와인": 1, "맥주": 1}
    assert body["country_count"] == 4 and body["product_total"] == 7  # 국가 모름·빈 국가 제외
    assert body["tasted_country_count"] is None


def test_countries_summary_with_tasted(client, pg_sessions):
    auth = make_user(pg_sessions, "alice")
    taste(client, auth, "s1", "2026-10-01T00:00:00+00:00")
    taste(client, auth, "s3", "2026-10-02T00:00:00+00:00")
    client.put("/v1/users/me/products/u1/favorite", headers=auth)  # 관심만은 마셔 본 수에 안 들어감
    body = client.get("/v1/dogam/countries", headers=auth).json()
    assert country(body, "826")["tasted"] == 2 and country(body, "826")["tasted_categories"] == {"위스키": 2}
    assert country(body, "840")["tasted"] == 0 and body["tasted_country_count"] == 1
    assert client.get("/v1/dogam/countries", headers={"Authorization": "Bearer nope"}).status_code == 401


# ── 국가별 상품 목록 ──────────────────────────────────────────────────────
def test_country_products_order_paging_and_filters(client, pg_sessions):
    first = client.get("/v1/dogam/countries/826/products?limit=2").json()
    assert first["country"]["total"] == 3
    assert [i["product"]["name"] for i in first["items"]] == ["Ardbeg 10", "Bowmore 12"]
    assert first["items"][0]["is_favorite"] is None and first["items"][0]["tasted_at"] is None
    second = client.get("/v1/dogam/countries/826/products?limit=2&cursor=" + first["next_cursor"]).json()
    assert [i["product"]["name"] for i in second["items"]] == ["Laphroaig 10"] and second["next_cursor"] is None

    wine = client.get("/v1/dogam/countries/840/products?category=와인").json()
    assert [i["product"]["id"] for i in wine["items"]] == ["u1"]

    auth = make_user(pg_sessions, "bob")
    taste(client, auth, "s2", "2026-10-03T09:00:00+09:00")
    client.put("/v1/users/me/products/s1/favorite", headers=auth)
    mine = client.get("/v1/dogam/countries/826/products", headers=auth).json()["items"]
    states = {i["product"]["id"]: (i["is_favorite"], i["tasted_at"] is not None) for i in mine}
    assert states == {"s1": (True, False), "s2": (False, True), "s3": (False, False)}
    only = client.get("/v1/dogam/countries/826/products?tasted_only=true", headers=auth).json()["items"]
    assert [i["product"]["id"] for i in only] == ["s2"]


def test_country_products_search_name_region_and_pagination(client, pg_sessions):
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE products SET region='Islay' WHERE id IN ('s1', 's2')"))
        db.execute(text("UPDATE products SET region='Highlands' WHERE id='s3'"))

    name = client.get("/v1/dogam/countries/826/products", params={"q": "ardBEG"})
    assert name.status_code == 200
    assert [i["product"]["id"] for i in name.json()["items"]] == ["s1"]

    region = client.get("/v1/dogam/countries/826/products", params={"q": "islay", "limit": 1})
    assert region.status_code == 200
    first = region.json()
    assert [i["product"]["id"] for i in first["items"]] == ["s1"]
    assert first["next_cursor"]
    second = client.get("/v1/dogam/countries/826/products",
                        params={"q": "islay", "limit": 1, "cursor": first["next_cursor"]}).json()
    assert [i["product"]["id"] for i in second["items"]] == ["s2"]
    assert second["next_cursor"] is None

    filtered = client.get("/v1/dogam/countries/826/products",
                          params={"q": "Islay", "category": "와인"}).json()
    assert filtered["items"] == []
    assert filtered["country"]["total"] == 3  # 국가 전체 통계는 검색 결과와 무관

    empty = client.get("/v1/dogam/countries/826/products", params={"q": "  "}).json()
    assert len(empty["items"]) == 3
    assert client.get("/v1/dogam/countries/826/products", params={"q": "x" * 101}).status_code == 422


def test_country_products_search_literal_wildcards(client, pg_sessions):
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE products SET region='100%_Islay' WHERE id='s1'"))

    literal = client.get("/v1/dogam/countries/826/products", params={"q": "%_"}).json()
    assert [i["product"]["id"] for i in literal["items"]] == ["s1"]
    no_pattern_expansion = client.get("/v1/dogam/countries/826/products", params={"q": "%"}).json()
    assert [i["product"]["id"] for i in no_pattern_expansion["items"]] == ["s1"]


def test_country_products_errors(client):
    res = client.get("/v1/dogam/countries/999/products")
    assert res.status_code == 404 and res.json()["error"]["code"] == "country_not_found"
    res = client.get("/v1/dogam/countries/826/products?tasted_only=true")
    assert res.status_code == 401 and res.json()["error"]["code"] == "missing_access_token"
    res = client.get("/v1/dogam/countries/826/products?cursor=bad")
    assert res.status_code == 400 and res.json()["error"]["code"] == "invalid_cursor"
    assert client.get("/v1/dogam/countries/826/products?category=소주").status_code == 422


def test_country_summary_cache_refreshes_after_clear(client, pg_sessions):
    assert country(client.get("/v1/dogam/countries").json(), "410")["total"] == 1
    with pg_sessions.begin() as db:
        db.execute(text("INSERT INTO products(id,name,category,country,source) VALUES ('k2','Cass','맥주','대한민국','t')"))
    assert country(client.get("/v1/dogam/countries").json(), "410")["total"] == 1  # 캐시
    dogam_service.clear_cache()
    assert country(client.get("/v1/dogam/countries").json(), "410")["total"] == 2


# ── 취향 리포트 ───────────────────────────────────────────────────────────
def test_taste_report_needs_three_flavored_products(client, pg_sessions):
    assert client.get("/v1/users/me/taste-report").status_code == 401
    auth = make_user(pg_sessions, "carol")
    empty = client.get("/v1/users/me/taste-report", headers=auth).json()
    assert empty["tasted_count"] == 0 and empty["enough_data"] is False and empty["axes"] == []
    assert empty["summary_text"] is None and empty["average_abv"] is None and empty["recent"] == []

    add_flavor(pg_sessions, "s1", peat_smoky=9, body=7)
    taste(client, auth, "s1", "2026-10-01T00:00:00+00:00")
    taste(client, auth, "k1", "2026-10-02T00:00:00+00:00")  # 향미 점수 없음
    report = client.get("/v1/users/me/taste-report", headers=auth).json()
    assert report["tasted_count"] == 2 and report["flavor_product_count"] == 1
    assert report["enough_data"] is False and report["top_axes"] == []
    assert report["categories"] == [{"value": "맥주", "count": 1}, {"value": "위스키", "count": 1}]
    assert report["countries"] == [{"iso": "410", "name": "대한민국", "count": 1},
                                   {"iso": "826", "name": "영국", "count": 1}]
    assert [r["product"]["id"] for r in report["recent"]] == ["k1", "s1"]  # 최근 순


def test_taste_report_profile_and_top_axes(client, pg_sessions):
    auth = make_user(pg_sessions, "dave")
    add_flavor(pg_sessions, "s1", peat_smoky=9, body=7, alcohol=10, sweet=2)
    add_flavor(pg_sessions, "s2", peat_smoky=8, body=6, alcohol=10, sweet=3)
    add_flavor(pg_sessions, "u1", fruity=8, body=6, alcohol=9, sweet=4)
    for pid, day in (("s1", "01"), ("s2", "02"), ("u1", "03")):
        taste(client, auth, pid, f"2026-10-{day}T00:00:00+00:00")
    report = client.get("/v1/users/me/taste-report", headers=auth).json()
    assert report["enough_data"] is True and report["flavor_product_count"] == 3
    axes = {a["axis"]: a for a in report["axes"]}
    assert axes["body"]["average"] == pytest.approx(6.3) and axes["body"]["product_count"] == 3
    assert axes["peat_smoky"]["product_count"] == 2 and axes["peat_smoky"]["level"] == "높음"
    top = [a["axis"] for a in report["top_axes"]]
    assert "alcohol" not in top  # 알코올은 주종 구조라 두드러진 맛에서 제외
    assert top[0] == "peat_smoky" and "fruity" not in top  # 3개 중 1개에만 있는 항목은 제외
    assert report["summary_text"].startswith("마신 술들은 피트·스모키")
    assert report["trend_text"] is None and report["average_abv"] == pytest.approx(33.3)


def test_taste_report_trend(client, pg_sessions):
    auth = make_user(pg_sessions, "erin")
    peaty = ["s1", "s2", "s3"]
    fruity = ["u1", "i1", "k1"]
    for pid in peaty:
        add_flavor(pg_sessions, pid, peat_smoky=9, fruity=2, body=5)
    for pid in fruity:
        add_flavor(pg_sessions, pid, peat_smoky=1, fruity=9, body=5)
    for day, pid in enumerate(peaty + fruity, start=1):
        taste(client, auth, pid, f"2026-10-{day:02d}T00:00:00+00:00")
    report = client.get("/v1/users/me/taste-report", headers=auth).json()
    assert report["earlier_top_axes"][0] == "피트·스모키" and report["recent_top_axes"][0] == "과일향"
    assert report["trend_text"] == "최근에는 과일향 쪽으로 옮겨 가고 있어요 (이전: 피트·스모키)"


# ── 상품 상세 ─────────────────────────────────────────────────────────────
def test_product_detail_public_fields(client, pg_sessions):
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE products SET brand='Ardbeg', variety='싱글 몰트', style_orig='Single Malt', "
                        "region='아일라', description='Smoky and rich.', attributes=CAST(:a AS jsonb), "
                        "image_url='https://img.example/ardbeg.png' WHERE id='s1'"),
                   {"a": '{"age": 10, "cask": "bourbon"}'})
    body = client.get("/v1/products/s1").json()
    assert body["name"] == "Ardbeg 10" and body["brand"] == "Ardbeg" and body["category"] == "위스키"
    assert body["variety"] == "싱글 몰트" and body["style"] == "Single Malt" and body["abv"] == 46.0
    assert body["origin"] == {"country": "스코틀랜드", "iso": "826", "name_ko": "영국",
                              "name_en": "United Kingdom", "region": "아일라"}
    assert body["description"] == "Smoky and rich." and body["attributes"] == {"age": 10, "cask": "bourbon"}
    assert body["image_url"] == "https://img.example/ardbeg.png" and body["source"] == "test"
    assert body["is_active"] is True and body["me"] is None
    unknown = client.get("/v1/products/x1").json()["origin"]
    assert unknown == {"country": "아틀란티스", "iso": None, "name_ko": None, "name_en": None, "region": ""}


def test_product_detail_my_state_and_inactive_visibility(client, pg_sessions):
    assert client.get("/v1/products/missing").status_code == 404
    res = client.get("/v1/products/s4")  # 비활성
    assert res.status_code == 404 and res.json()["error"]["code"] == "product_not_found"

    auth = make_user(pg_sessions, "fay")
    state = client.get("/v1/products/s2", headers=auth).json()["me"]
    assert state == {"is_favorite": False, "tasted_at": None, "has_review": False}
    client.put("/v1/users/me/products/s2/favorite", headers=auth)
    client.post("/v1/products/s2/reviews", json={"type": "short", "scores": {"sweet": 3}}, headers=auth)
    state = client.get("/v1/products/s2", headers=auth).json()["me"]
    assert state["is_favorite"] is True and state["has_review"] is True

    # 보관함에 담은 뒤 비활성이 된 상품은 본인에게만 보인다
    taste(client, auth, "s3", "2026-10-01T00:00:00+00:00")
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE products SET is_active=false WHERE id='s3'"))
    mine = client.get("/v1/products/s3", headers=auth)
    assert mine.status_code == 200 and mine.json()["is_active"] is False and mine.json()["me"]["tasted_at"]
    assert client.get("/v1/products/s3").status_code == 404
    assert client.get("/v1/products/s3", headers=make_user(pg_sessions, "gus")).status_code == 404
    assert client.get("/v1/products/s1", headers={"Authorization": "Bearer nope"}).status_code == 401
