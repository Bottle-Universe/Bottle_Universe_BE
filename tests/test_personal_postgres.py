"""Opt-in PostgreSQL integration for personal records: collection (favorite / tasted) and scan history."""
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from bottleuniverse import api
from bottleuniverse.api import app
from bottleuniverse.auth.config import AuthSettings, get_auth_settings
from bottleuniverse.auth.models import User
from bottleuniverse.auth.security import access_token
from bottleuniverse.database import Base, get_db
from bottleuniverse.models import LabelExtraction
from bottleuniverse.personal.models import ScanHistory, UserProduct
from bottleuniverse.personal.service import summarize_result

SETTINGS = AuthSettings(_env_file=None, app_env="development", email_backend="console",
                        email_verification_url="bottleuniverse://verify",
                        google_redirect_uris=None, kakao_redirect_uris=None, cors_allowed_origins=None)


@pytest.fixture(scope="module")
def pg_sessions():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL for isolated PostgreSQL integration tests")
    admin = create_engine(url)
    schema = "bu_personal_test_" + uuid.uuid4().hex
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


class FakeExtractor:
    name = "fake"

    def __init__(self):
        self.confidence = 0.9

    def extract(self, image_bytes=None, hint=None):
        return LabelExtraction(producer="Laphroaig", expression="10", country="Scotland", confidence=self.confidence)


class FakeLookup:
    size = 3

    def __init__(self):
        self.result = {"status": "MISS", "top_local_score": 0.1, "web_result": None}

    def lookup(self, extraction):
        return self.result


@pytest.fixture
def client(pg_sessions):
    with pg_sessions.begin() as db:
        for table in ("scan_histories", "user_products", "products"):
            db.execute(text("DELETE FROM " + table))
        db.execute(text("DELETE FROM users"))
        rows = [("w1", "Laphroaig 10", "위스키", "Scotland", 40, True),
                ("w2", "Ardbeg 10", "위스키", "Scotland", 46, True),
                ("r1", "Rioja Reserva", "와인", "Spain", 14, True),
                ("gone", "Retired Beer", "맥주", "Germany", None, False)]
        for pid, name, category, country, abv, active in rows:
            db.execute(text("INSERT INTO products(id,name,category,country,abv,source,is_active) "
                            "VALUES (:i,:n,:c,:co,:a,'test',:ac)"),
                       {"i": pid, "n": name, "c": category, "co": country, "a": abv, "ac": active})

    def override_db():
        with pg_sessions() as session:
            yield session

    saved_overrides = dict(app.dependency_overrides)
    saved_state = dict(api.state)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_auth_settings] = lambda: SETTINGS
    api.state["service"] = FakeLookup()
    api.state["extractor"] = FakeExtractor()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved_overrides)
        api.state.clear()
        api.state.update(saved_state)


def parse(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def make_user(pg_sessions, nickname):
    with pg_sessions.begin() as db:
        user = User(nickname=nickname, nickname_key=nickname.lower(), is_email_verified=True)
        db.add(user)
        db.flush()
        user_id = user.id
    return user_id, {"Authorization": "Bearer " + access_token(user_id, SETTINGS)[0]}


# ── 보관함 ───────────────────────────────────────────────────────────────
def test_favorite_and_tasted_are_independent(client, pg_sessions):
    _, auth = make_user(pg_sessions, "alice")
    state = client.get("/v1/users/me/products/w1", headers=auth).json()
    assert state == {"product_id": "w1", "is_favorite": False, "tasted": False, "tasted_at": None, "updated_at": None}

    state = client.put("/v1/users/me/products/w1/favorite", headers=auth).json()
    assert state["is_favorite"] is True and state["tasted"] is False  # 관심만으로 마셔 봄을 기록하지 않음

    state = client.put("/v1/users/me/products/w1/tasted", headers=auth).json()
    assert state["is_favorite"] is True and state["tasted"] is True and state["tasted_at"]

    state = client.delete("/v1/users/me/products/w1/favorite", headers=auth).json()
    assert state["is_favorite"] is False and state["tasted"] is True

    state = client.delete("/v1/users/me/products/w1/tasted", headers=auth).json()
    assert state["updated_at"] is None  # 둘 다 해제하면 행 삭제
    with pg_sessions() as db:
        assert db.query(UserProduct).count() == 0
    # 해제는 반복해도 같은 결과
    assert client.delete("/v1/users/me/products/w1/tasted", headers=auth).status_code == 200


def test_tasted_at_rules(client, pg_sessions):
    _, auth = make_user(pg_sessions, "bob")
    when = "2026-10-03T19:30:00+09:00"
    state = client.put("/v1/users/me/products/r1/tasted", json={"tasted_at": when}, headers=auth).json()
    assert parse(state["tasted_at"]) == parse(when)
    # 다시 기록하면 시각을 덮어쓴다
    later = "2026-11-01T12:00:00+00:00"
    state = client.put("/v1/users/me/products/r1/tasted", json={"tasted_at": later}, headers=auth).json()
    assert parse(state["tasted_at"]) == parse(later)

    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    res = client.put("/v1/users/me/products/r1/tasted", json={"tasted_at": future}, headers=auth)
    assert res.status_code == 422 and res.json()["error"]["code"] == "tasted_at_in_future"
    naive = client.put("/v1/users/me/products/r1/tasted", json={"tasted_at": "2026-10-03T19:30:00"}, headers=auth)
    assert naive.status_code == 422


def test_batch_tasted_atomic_upsert_and_favorites(client, pg_sessions):
    _, auth = make_user(pg_sessions, "batch_user")
    assert client.post("/v1/users/me/products/tasted:batch", json={"items": [
        {"product_id": "w1"}
    ]}).status_code == 401
    favorite = client.put("/v1/users/me/products/w1/favorite", headers=auth)
    assert favorite.status_code == 200

    when = "2026-10-03T19:30:00+09:00"
    res = client.post("/v1/users/me/products/tasted:batch", json={"items": [
        {"product_id": "w1", "tasted_at": when},
        {"product_id": "w2", "tasted_at": when},
    ]}, headers=auth)
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    assert [item["product_id"] for item in items] == ["w1", "w2"]
    assert items[0]["is_favorite"] is True
    assert all(parse(item["tasted_at"]) == parse(when) for item in items)
    assert all(item["tasted"] for item in items)

    # 재요청해도 중복 행을 생성하지 않고 기존 관심 표시를 유지한다.
    repeated = client.post("/v1/users/me/products/tasted:batch", json={"items": [
        {"product_id": "w1", "tasted_at": when},
        {"product_id": "w2"},
    ]}, headers=auth)
    assert repeated.status_code == 200
    assert repeated.json()["items"][0]["is_favorite"] is True
    assert repeated.json()["items"][1]["tasted_at"] is not None
    with pg_sessions() as db:
        assert db.query(UserProduct).filter_by(user_id=db.query(UserProduct.user_id).filter_by(product_id="w1").scalar()).count() == 2


def test_batch_tasted_rejects_invalid_items_without_partial_writes(client, pg_sessions):
    user_id, auth = make_user(pg_sessions, "batch_errors")
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    cases = [
        ([{"product_id": "w1"}, {"product_id": "gone"}], 404, "product_not_found"),
        ([{"product_id": "w1"}, {"product_id": "missing"}], 404, "product_not_found"),
        ([{"product_id": "w1"}, {"product_id": "w2", "tasted_at": future}], 422, "tasted_at_in_future"),
    ]
    for items, status, code in cases:
        res = client.post("/v1/users/me/products/tasted:batch", json={"items": items}, headers=auth)
        assert res.status_code == status
        assert res.json()["error"]["code"] == code
        with pg_sessions() as db:
            assert db.query(UserProduct).filter_by(user_id=user_id).count() == 0

    for items in ([], [{"product_id": "w1"}, {"product_id": "w1"}],
                  [{"product_id": "w1", "tasted_at": "2026-10-01T12:00:00"}]):
        assert client.post("/v1/users/me/products/tasted:batch", json={"items": items}, headers=auth).status_code == 422
    assert client.post("/v1/users/me/products/tasted:batch", json={"items": [
        {"product_id": "w1"} for _ in range(101)
    ]}, headers=auth).status_code == 422


def test_collection_requires_auth_and_active_product(client, pg_sessions):
    assert client.put("/v1/users/me/products/w1/favorite").status_code == 401
    assert client.get("/v1/users/me/products").status_code == 401
    _, auth = make_user(pg_sessions, "carol")
    for pid in ("gone", "missing"):
        res = client.put(f"/v1/users/me/products/{pid}/favorite", headers=auth)
        assert res.status_code == 404 and res.json()["error"]["code"] == "product_not_found"
    assert client.get("/v1/users/me/products/missing", headers=auth).status_code == 404
    # 비활성 상품도 이미 보관함에 있으면 조회·해제할 수 있다
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE products SET is_active=true WHERE id='gone'"))
    client.put("/v1/users/me/products/gone/tasted", headers=auth)
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE products SET is_active=false WHERE id='gone'"))
    items = client.get("/v1/users/me/products", headers=auth).json()["items"]
    assert [(i["product"]["id"], i["product"]["is_active"]) for i in items] == [("gone", False)]
    assert client.delete("/v1/users/me/products/gone/tasted", headers=auth).json()["tasted"] is False


def test_collection_list_filters_and_pages(client, pg_sessions):
    _, auth = make_user(pg_sessions, "dave")
    other_id, other = make_user(pg_sessions, "erin")
    client.put("/v1/users/me/products/w1/tasted", json={"tasted_at": "2026-09-01T00:00:00+00:00"}, headers=auth)
    client.put("/v1/users/me/products/w2/tasted", json={"tasted_at": "2026-10-01T00:00:00+00:00"}, headers=auth)
    client.put("/v1/users/me/products/r1/favorite", headers=auth)
    client.put("/v1/users/me/products/w1/favorite", headers=other)

    tasted = client.get("/v1/users/me/products?filter=tasted", headers=auth).json()
    assert [i["product"]["id"] for i in tasted["items"]] == ["w2", "w1"]  # 마신 시각 최신순
    favorite = client.get("/v1/users/me/products?filter=favorite", headers=auth).json()
    assert [i["product"]["id"] for i in favorite["items"]] == ["r1"]

    first = client.get("/v1/users/me/products?limit=2", headers=auth).json()
    assert len(first["items"]) == 2 and first["next_cursor"]
    second = client.get("/v1/users/me/products?limit=2&cursor=" + first["next_cursor"], headers=auth).json()
    seen = [i["product"]["id"] for i in first["items"] + second["items"]]
    assert sorted(seen) == ["r1", "w1", "w2"] and second["next_cursor"] is None
    bad = client.get("/v1/users/me/products?cursor=nope", headers=auth)
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_cursor"
    assert client.get("/v1/users/me/products?filter=weird", headers=auth).status_code == 422


def test_collection_summary(client, pg_sessions):
    _, auth = make_user(pg_sessions, "fay")
    for pid in ("w1", "w2", "r1"):
        client.put(f"/v1/users/me/products/{pid}/tasted", headers=auth)
    client.put("/v1/users/me/products/w1/favorite", headers=auth)
    summary = client.get("/v1/users/me/products/summary", headers=auth).json()
    assert summary["tasted_count"] == 3 and summary["favorite_count"] == 1
    assert summary["categories"] == [{"value": "위스키", "count": 2}, {"value": "와인", "count": 1}]
    assert summary["countries"] == [{"value": "Scotland", "count": 2}, {"value": "Spain", "count": 1}]
    assert summary["average_abv"] == pytest.approx(33.3)
    empty = client.get("/v1/users/me/products/summary", headers=make_user(pg_sessions, "gus")[1]).json()
    assert empty == {"tasted_count": 0, "favorite_count": 0, "categories": [], "countries": [], "average_abv": None}


def test_collection_constraints(pg_sessions):
    user_id, _ = make_user(pg_sessions, "hank")
    with pg_sessions() as db:
        db.execute(text("INSERT INTO products(id,name,category,source) VALUES ('c1','C','위스키','t') "
                        "ON CONFLICT DO NOTHING"))
        db.commit()
        db.add(UserProduct(user_id=user_id, product_id="c1", is_favorite=False, tasted_at=None))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        db.add(UserProduct(user_id=user_id, product_id="c1", is_favorite=True))
        db.commit()
        # 개인 기록이 참조하는 상품은 삭제할 수 없다(RESTRICT), 회원 삭제는 CASCADE
        with pytest.raises(IntegrityError):
            db.execute(text("DELETE FROM products WHERE id='c1'"))
            db.commit()
        db.rollback()
        db.execute(text("DELETE FROM users WHERE id=:u"), {"u": user_id})
        db.commit()
        assert db.query(UserProduct).filter_by(product_id="c1").count() == 0


# ── 스캔 이력 ─────────────────────────────────────────────────────────────
def test_summarize_result_shapes():
    hit = {"status": "HIT", "score": 0.93, "product": {"id": "w1"}}
    assert summarize_result(hit) == ("HIT", "w1", [{"product_id": "w1", "score": 0.93}], 0.93)
    amb = {"status": "AMBIGUOUS", "candidates": [{"score": 0.7, "product": {"id": f"p{i}"}} for i in range(12)]}
    status, matched, candidates, score = summarize_result(amb)
    assert (status, matched, len(candidates), score) == ("AMBIGUOUS", None, 10, 0.7)
    assert summarize_result({"status": "MISS", "top_local_score": 0.2}) == ("MISS", None, [], 0.2)
    assert summarize_result({"status": "ENRICHED", "product": {"id": "web_1"}})[1] == "web_1"
    with pytest.raises(ValueError):
        summarize_result({"status": "WHAT"})


def test_scan_saves_history_only_for_signed_in_users(client, pg_sessions):
    lookup = api.state["service"]
    lookup.result = {"status": "HIT", "score": 0.95, "why": {}, "product": {"id": "w1", "name": "Laphroaig 10"}}
    anon = client.post("/scan_base64", json={"image_base64": ""})
    assert anon.status_code == 200 and anon.json()["scan_id"] is None
    with pg_sessions() as db:
        assert db.query(ScanHistory).count() == 0

    _, auth = make_user(pg_sessions, "ivy")
    res = client.post("/scan_base64", json={"image_base64": ""}, headers=auth).json()
    assert res["result"]["status"] == "HIT" and res["scan_id"]
    lookup.result = {"status": "AMBIGUOUS", "candidates": [{"score": 0.71, "product": {"id": "w2"}},
                                                           {"score": 0.65, "product": {"id": "w1"}}]}
    multipart = client.post("/scan", data={"producer": "Ardbeg"}, headers=auth).json()
    assert multipart["scan_id"]

    page = client.get("/v1/users/me/scans", headers=auth).json()
    assert [s["result_status"] for s in page["items"]] == ["AMBIGUOUS", "HIT"]
    amb, hit = page["items"]
    assert amb["matched_product"] is None and amb["match_score"] == pytest.approx(0.71)
    assert amb["candidates"] == [{"product_id": "w2", "score": 0.71}, {"product_id": "w1", "score": 0.65}]
    assert hit["matched_product"]["id"] == "w1" and hit["extraction_confidence"] == pytest.approx(0.9)
    assert hit["extraction"] == {"producer": "Laphroaig", "expression": "10", "country": "Scotland"}

    bad = client.post("/scan_base64", json={"image_base64": ""}, headers={"Authorization": "Bearer nope"})
    assert bad.status_code == 401


def test_scan_history_paging_privacy_and_delete(client, pg_sessions):
    _, auth = make_user(pg_sessions, "jay")
    _, other = make_user(pg_sessions, "kim")
    api.state["service"].result = {"status": "MISS", "top_local_score": 0.12, "web_result": None}
    api.state["extractor"].confidence = 3.5  # 범위를 벗어난 confidence는 저장하지 않는다
    ids = [client.post("/scan_base64", json={"image_base64": ""}, headers=auth).json()["scan_id"] for _ in range(3)]
    client.post("/scan_base64", json={"image_base64": ""}, headers=other)

    first = client.get("/v1/users/me/scans?limit=2", headers=auth).json()
    second = client.get("/v1/users/me/scans?limit=2&cursor=" + first["next_cursor"], headers=auth).json()
    listed = [s["id"] for s in first["items"] + second["items"]]
    assert sorted(listed) == sorted(ids) and second["next_cursor"] is None
    assert first["items"][0]["extraction_confidence"] is None

    assert client.delete(f"/v1/users/me/scans/{ids[0]}", headers=other).status_code == 404  # 남의 이력
    assert client.delete(f"/v1/users/me/scans/{ids[0]}", headers=auth).status_code == 204
    assert client.delete(f"/v1/users/me/scans/{ids[0]}", headers=auth).status_code == 404
    assert len(client.get("/v1/users/me/scans", headers=auth).json()["items"]) == 2


def test_scan_history_failure_does_not_break_scan(client, pg_sessions):
    _, auth = make_user(pg_sessions, "lee")
    api.state["service"].result = {"status": "HIT", "score": 0.9, "product": {"id": "not-in-db"}}
    res = client.post("/scan_base64", json={"image_base64": ""}, headers=auth).json()
    assert res["scan_id"]  # DB에 없는 상품은 연결하지 않고 이력만 저장
    scan = client.get("/v1/users/me/scans", headers=auth).json()["items"][0]
    assert scan["matched_product"] is None and scan["candidates"] == [{"product_id": "not-in-db", "score": 0.9}]
    api.state["service"].result = {"status": "WHAT"}
    res = client.post("/scan_base64", json={"image_base64": ""}, headers=auth)
    assert res.status_code == 200 and res.json()["scan_id"] is None


def test_migration_matches_models_and_roundtrips(pg_sessions):
    with pg_sessions.begin() as db:
        inspector = inspect(db.connection())
        for table in ("user_products", "scan_histories"):
            db_columns = {c["name"]: c["nullable"] for c in inspector.get_columns(table)}
            model_columns = {c.name: c.nullable for c in Base.metadata.tables[table].columns}
            assert db_columns == model_columns, table
        assert {"ix_scan_histories_user_created"} <= {i["name"] for i in inspector.get_indexes("scan_histories")}
        config = Config("alembic.ini")
        config.attributes["connection"] = db.connection()
        command.downgrade(config, "0005_export_dataset")
        assert db.scalar(text("SELECT to_regclass('user_products')")) is None
        command.upgrade(config, "head")
        assert db.scalar(text("SELECT to_regclass('scan_histories')")) is not None
