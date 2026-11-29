"""Opt-in PostgreSQL integration for reviews and flavor aggregation (disposable schema)."""
import json
import os
import threading
import uuid

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from bottleuniverse.api import app
from bottleuniverse.auth.config import AuthSettings, get_auth_settings
from bottleuniverse.auth.models import User
from bottleuniverse.auth.security import access_token
from bottleuniverse.database import Base, get_db
from bottleuniverse.flavor.axes import AXES
from bottleuniverse.reviews import service
from bottleuniverse.reviews.analysis import AnalysisError, AnalysisResult, AnalyzerUnavailable
from bottleuniverse.reviews.import_export import InvalidExport, import_export
from bottleuniverse.reviews.import_product_flavor import InvalidFlavorFile, import_flavor_file
from bottleuniverse.reviews.config import ReviewSettings, get_review_settings
from bottleuniverse.reviews.models import FlavorObservation, ProductReview
from bottleuniverse.reviews.worker import run_batch

SETTINGS = AuthSettings(_env_file=None, app_env="development", email_backend="console",
                        email_verification_url="bottleuniverse://verify",
                        google_redirect_uris=None, kakao_redirect_uris=None, cors_allowed_origins=None)


@pytest.fixture(scope="module")
def pg_sessions():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL for isolated PostgreSQL integration tests")
    admin = create_engine(url)
    schema = "bu_review_test_" + uuid.uuid4().hex
    with admin.begin() as db:
        db.execute(text("CREATE SCHEMA " + schema))
    engine = create_engine(url, connect_args={"options": "-csearch_path=" + schema})
    config = Config("alembic.ini")
    try:
        with engine.begin() as db:
            config.attributes["connection"] = db
            command.upgrade(config, "0002_products")
            db.execute(text("INSERT INTO users(id,nickname,nickname_key,is_email_verified,is_active,created_at,updated_at) "
                            "VALUES ('sentinel','sentinel','sentinel',false,true,now(),now())"))
            command.upgrade(config, "head")
            assert db.scalar(text("SELECT count(*) FROM users")) == 1
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(text("DROP SCHEMA " + schema + " CASCADE"))
        admin.dispose()


@pytest.fixture
def client(pg_sessions):
    with pg_sessions.begin() as db:
        db.execute(text("DELETE FROM flavor_observations"))
        db.execute(text("DELETE FROM product_reviews"))
        db.execute(text("DELETE FROM products"))
        db.execute(text("DELETE FROM users WHERE id <> 'sentinel'"))
        for pid, name, category, active in [("p1", "Test Whisky", "위스키", True), ("p2", "Test Wine", "와인", True),
                                            ("gone", "Retired Beer", "맥주", False)]:
            db.execute(text("INSERT INTO products(id,name,category,source,is_active) VALUES (:i,:n,:c,'test',:a)"),
                       {"i": pid, "n": name, "c": category, "a": active})

    def override_db():
        with pg_sessions() as session:
            yield session

    saved = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_auth_settings] = lambda: SETTINGS
    app.dependency_overrides[get_review_settings] = lambda: ReviewSettings(_env_file=None)
    try:
        yield TestClient(app)  # no context manager: the catalog/AI lifespan is not needed here
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)


def make_user(pg_sessions, nickname):
    with pg_sessions.begin() as db:
        user = User(nickname=nickname, nickname_key=nickname.lower(), is_email_verified=True)
        db.add(user)
        db.flush()
        user_id = user.id
    return user_id, {"Authorization": "Bearer " + access_token(user_id, SETTINGS)[0]}


def short(**scores):
    return {"type": "short", "scores": scores}


def axis(flavor, name):
    return next(item for item in flavor["axes"] if item["axis"] == name)


def add_product_ai(pg_sessions, product_id, key="description", **scores):
    with pg_sessions.begin() as db:
        db.add(FlavorObservation(id=uuid.uuid4(), product_id=product_id, source_type="product_ai", source_key=key,
                                 model_name="test-model", prompt_version="test-v1", evidence={}, **scores))


def test_short_review_crud_and_my_reviews(client, pg_sessions):
    _, auth = make_user(pg_sessions, "alice")
    assert client.post("/v1/products/p1/reviews", json=short(sweet=7)).status_code == 401

    created = client.post("/v1/products/p1/reviews", json=short(sweet=7, peat_smoky=0), headers=auth)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["type"] == "short" and body["body"] is None and body["author"] == {"nickname": "alice"}
    assert body["scores"]["sweet"] == 7 and body["scores"]["peat_smoky"] == 0 and body["scores"]["acidity"] is None
    assert set(body["scores"]) == set(AXES) and body["analysis"]["status"] == "not_required"

    dup = client.post("/v1/products/p1/reviews", json=short(sweet=1), headers=auth)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "review_already_exists"
    dup_long = client.post("/v1/products/p1/reviews", json={"type": "long", "body": "달콤하고 스모키한 위스키"}, headers=auth)
    assert dup_long.status_code == 409

    updated = client.put("/v1/products/p1/reviews/me", json=short(acidity=4), headers=auth)
    assert updated.status_code == 200
    assert updated.json()["scores"]["sweet"] is None and updated.json()["scores"]["acidity"] == 4
    assert updated.json()["id"] == body["id"]
    assert client.get("/v1/products/p1/reviews/me", headers=auth).json()["scores"]["acidity"] == 4

    mine = client.get("/v1/users/me/reviews", headers=auth).json()
    assert [item["product"]["id"] for item in mine["items"]] == ["p1"] and mine["next_cursor"] is None

    assert client.delete("/v1/products/p1/reviews/me", headers=auth).status_code == 204
    assert client.get("/v1/products/p1/reviews/me", headers=auth).status_code == 404
    assert client.delete("/v1/products/p1/reviews/me", headers=auth).json()["error"]["code"] == "review_not_found"
    assert client.put("/v1/products/p1/reviews/me", json=short(acidity=4), headers=auth).status_code == 404
    with pg_sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM flavor_observations")) == 0


@pytest.mark.parametrize("payload", [
    short(),
    short(sweet=None),
    short(sweet=11),
    short(sweet=-1),
    short(sweet=7.5),
    short(sweet="7"),
    short(sweet=True),
    short(unknown_axis=3),
    {"type": "short", "scores": {"sweet": 3}, "body": "본문은 짧은 리뷰에 넣지 않음"},
    {"type": "long", "body": "짧음"},
    {"type": "long", "body": "x" * 5001},
    {"type": "long", "body": "충분히 긴 본문입니다 정말로", "scores": {"sweet": 3}},
    {"type": "rating", "rating": 5},
    {"scores": {"sweet": 3}},
])
def test_invalid_review_payloads_are_rejected(client, pg_sessions, payload):
    _, auth = make_user(pg_sessions, "bob")
    response = client.post("/v1/products/p1/reviews", json=payload, headers=auth)
    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"


def test_aggregate_is_sum_over_count_with_equal_weights(client, pg_sessions):
    add_product_ai(pg_sessions, "p1", sweet=6, body=5)
    _, a = make_user(pg_sessions, "short_user")
    long_id, b = make_user(pg_sessions, "long_user")
    assert client.post("/v1/products/p1/reviews", json=short(sweet=8, acidity=0), headers=a).status_code == 201
    review = client.post("/v1/products/p1/reviews", json={"type": "long", "body": "꿀처럼 달고 은은한 바닐라"}, headers=b).json()
    assert review["analysis"]["status"] == "pending" and all(v is None for v in review["scores"].values())

    flavor = client.get("/v1/products/p1/flavor").json()
    assert axis(flavor, "sweet") == {"axis": "sweet", "label": "단맛", "average": 7.0, "count": 2}
    assert flavor["review_count"] == 2 and flavor["user_review_count"] == 1
    assert flavor["app_scored_review_count"] == 1 and flavor["external_scored_review_count"] == 0

    with pg_sessions() as db:
        assert service.record_long_review_analysis(db, uuid.UUID(review["id"]), 1, {"sweet": 7, "oak_vanilla": 6},
                                                   model_name="claude-test", prompt_version="review-v1",
                                                   evidence={"sweet": "꿀처럼 달고"})
    flavor = client.get("/v1/products/p1/flavor").json()
    # AI 6 + short 8 + long 7 → 7.0 (평균의 평균이 아님), 평가 수 3
    assert axis(flavor, "sweet")["average"] == 7.0 and axis(flavor, "sweet")["count"] == 3
    assert axis(flavor, "acidity") == {"axis": "acidity", "label": "산미", "average": 0.0, "count": 1}
    assert axis(flavor, "body")["count"] == 1 and axis(flavor, "tannin") == {"axis": "tannin", "label": "탄닌", "average": None, "count": 0}
    assert flavor["user_review_count"] == 2 and flavor["ai_evaluation_count"] == 1
    assert flavor["includes_ai"] is True and flavor["insufficient_reviews"] is True and flavor["min_user_reviews"] == 3

    # 순서가 다른 업데이트: short 8 → 2 로 교체하면 (6+2+7)/3 = 5.0. (기존 평균 + 새 값)/2 = 4.5 가 되면 안 된다.
    client.put("/v1/products/p1/reviews/me", json=short(sweet=2), headers=a)
    assert axis(client.get("/v1/products/p1/flavor").json(), "sweet") == {
        "axis": "sweet", "label": "단맛", "average": 5.0, "count": 3}
    client.delete("/v1/products/p1/reviews/me", headers=a)
    flavor = client.get("/v1/products/p1/flavor").json()
    assert axis(flavor, "sweet")["average"] == 6.5 and axis(flavor, "sweet")["count"] == 2
    assert axis(flavor, "acidity")["count"] == 0 and flavor["user_review_count"] == 1

    with pg_sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM flavor_observations WHERE review_id IS NOT NULL")) == 1


def test_three_distinct_user_reviews_clear_insufficient_flag(client, pg_sessions):
    for index, score in enumerate([3, 4, 8]):
        _, auth = make_user(pg_sessions, f"u{index}")
        client.post("/v1/products/p2/reviews", json=short(fruity=score), headers=auth)
    flavor = client.get("/v1/products/p2/flavor").json()
    assert flavor["insufficient_reviews"] is False and flavor["includes_ai"] is False
    assert axis(flavor, "fruity") == {"axis": "fruity", "label": "과일향", "average": 5.0, "count": 3}
    rounded = [3, 3, 4]
    _, auth = make_user(pg_sessions, "u_round")
    client.post("/v1/products/p1/reviews", json=short(fruity=rounded[0]), headers=auth)
    for index, score in enumerate(rounded[1:]):
        _, other = make_user(pg_sessions, f"r{index}")
        client.post("/v1/products/p1/reviews", json=short(fruity=score), headers=other)
    assert axis(client.get("/v1/products/p1/flavor").json(), "fruity")["average"] == 3.33


def test_long_review_versions_guard_late_analysis(client, pg_sessions):
    _, auth = make_user(pg_sessions, "writer")
    review_id = uuid.UUID(client.post("/v1/products/p1/reviews",
                                      json={"type": "long", "body": "처음 쓴 본문: 피트 향이 강함"}, headers=auth).json()["id"])
    edited = client.put("/v1/products/p1/reviews/me", json={"type": "long", "body": "고친 본문: 과일 향이 풍부함"}, headers=auth).json()
    assert edited["analysis"]["status"] == "pending"

    with pg_sessions() as db:
        assert not service.record_long_review_analysis(db, review_id, 1, {"peat_smoky": 9},
                                                       model_name="m", prompt_version="v")
        assert service.record_long_review_analysis(db, review_id, 2, {"fruity": 8}, model_name="m", prompt_version="v")
    flavor = client.get("/v1/products/p1/flavor").json()
    assert axis(flavor, "peat_smoky")["count"] == 0 and axis(flavor, "fruity")["average"] == 8.0
    mine = client.get("/v1/products/p1/reviews/me", headers=auth).json()
    assert mine["analysis"]["status"] == "succeeded" and mine["scores"]["fruity"] == 8

    # 같은 본문 재제출은 분석 결과를 유지한다.
    same = client.put("/v1/products/p1/reviews/me", json={"type": "long", "body": "고친 본문: 과일 향이 풍부함"}, headers=auth).json()
    assert same["analysis"]["status"] == "succeeded" and same["scores"]["fruity"] == 8

    # 본문 수정 시 이전 분석은 즉시 집계에서 빠지고 재분석 대기가 된다.
    client.put("/v1/products/p1/reviews/me", json={"type": "long", "body": "세 번째 본문: 향을 잘 모르겠음"}, headers=auth)
    assert axis(client.get("/v1/products/p1/flavor").json(), "fruity")["count"] == 0
    with pg_sessions() as db:
        assert service.record_long_review_analysis(db, review_id, 3, {}, model_name="m", prompt_version="v")
    mine = client.get("/v1/products/p1/reviews/me", headers=auth).json()
    assert mine["analysis"]["status"] == "no_flavor" and mine["body"] == "세 번째 본문: 향을 잘 모르겠음"

    # 긴 리뷰 → 짧은 리뷰 전환 후 늦은 분석 결과는 버린다. 평가는 리뷰당 1행.
    switched = client.put("/v1/products/p1/reviews/me", json=short(spicy=5), headers=auth).json()
    assert switched["type"] == "short" and switched["body"] is None
    with pg_sessions() as db:
        assert not service.record_long_review_analysis(db, review_id, 3, {"fruity": 1}, model_name="m", prompt_version="v")
        assert not service.record_long_review_analysis(db, review_id, 4, {"fruity": 1}, model_name="m", prompt_version="v")
        assert db.scalar(text("SELECT count(*) FROM flavor_observations")) == 1
    # 짧은 → 긴 리뷰 전환은 슬라이더 점수를 집계에서 뺀다.
    client.put("/v1/products/p1/reviews/me", json={"type": "long", "body": "다시 긴 리뷰로 작성합니다"}, headers=auth)
    assert axis(client.get("/v1/products/p1/flavor").json(), "spicy")["count"] == 0

    client.delete("/v1/products/p1/reviews/me", headers=auth)
    with pg_sessions() as db:
        assert not service.record_long_review_analysis(db, review_id, 5, {"fruity": 1}, model_name="m", prompt_version="v")
        with pytest.raises(ValueError):
            service.record_long_review_analysis(db, review_id, 5, {"fruity": 11}, model_name="m", prompt_version="v")
        with pytest.raises(ValueError):
            service.record_long_review_analysis(db, review_id, 5, {"fruity": 1}, model_name="", prompt_version="v")


def test_unavailable_products_and_public_listing(client, pg_sessions):
    owner_id, auth = make_user(pg_sessions, "owner")
    assert client.post("/v1/products/missing/reviews", json=short(body=3), headers=auth).json()["error"]["code"] == "product_not_found"
    assert client.post("/v1/products/gone/reviews", json=short(body=3), headers=auth).status_code == 404
    assert client.get("/v1/products/gone/flavor").status_code == 404
    assert client.get("/v1/products/gone/reviews").status_code == 404

    with pg_sessions.begin() as db:
        db.add(ProductReview(id=uuid.uuid4(), user_id=owner_id, product_id="gone", review_type="short",
                             analysis_status="not_required", content_version=1, analysis_attempts=0))
    mine = client.get("/v1/users/me/reviews", headers=auth).json()["items"]
    assert mine[0]["product"] == {"id": "gone", "name": "Retired Beer", "category": "맥주", "is_active": False}
    assert client.put("/v1/products/gone/reviews/me", json=short(body=3), headers=auth).status_code == 404
    assert client.delete("/v1/products/gone/reviews/me", headers=auth).status_code == 204

    users = [make_user(pg_sessions, f"page{i}")[1] for i in range(3)]
    for auth_header in users:
        client.post("/v1/products/p2/reviews", json=short(body=3), headers=auth_header)
    first = client.get("/v1/products/p2/reviews", params={"limit": 2}).json()
    assert len(first["items"]) == 2 and first["next_cursor"]
    second = client.get("/v1/products/p2/reviews", params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert len(second["items"]) == 1 and second["next_cursor"] is None
    ids = [item["id"] for item in first["items"] + second["items"]]
    assert len(set(ids)) == 3 and "email" not in str(first)
    assert client.get("/v1/products/p2/reviews", params={"cursor": "not-a-cursor"}).json()["error"]["code"] == "invalid_cursor"
    assert client.get("/v1/products/p2/reviews", params={"limit": 51}).status_code == 422


def test_concurrent_creates_keep_one_review(client, pg_sessions):
    _, auth = make_user(pg_sessions, "racer")
    barrier = threading.Barrier(4)
    codes = []

    def post(score):
        barrier.wait()
        codes.append(client.post("/v1/products/p1/reviews", json=short(sweet=score), headers=auth).status_code)

    threads = [threading.Thread(target=post, args=(score,)) for score in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(codes) == [201, 409, 409, 409]
    flavor = client.get("/v1/products/p1/flavor").json()
    assert axis(flavor, "sweet")["count"] == 1 and flavor["user_review_count"] == 1


def test_deleting_user_removes_reviews_from_aggregate(client, pg_sessions):
    user_id, auth = make_user(pg_sessions, "leaver")
    client.post("/v1/products/p1/reviews", json=short(finish=9), headers=auth)
    with pg_sessions.begin() as db:
        db.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
    flavor = client.get("/v1/products/p1/flavor").json()
    assert axis(flavor, "finish")["count"] == 0 and flavor["review_count"] == 0


def test_database_constraints(client, pg_sessions):
    user_id, _ = make_user(pg_sessions, "constraint")
    add_product_ai(pg_sessions, "p1", sweet=5)
    cases = [
        # 같은 기존 AI 평가(같은 source_key)는 행 교체만 허용하고 평가 수를 늘리지 않는다.
        dict(source_type="product_ai", source_key="description", model_name="m", prompt_version="v", sweet=6),
        # 모든 항목이 NULL인 평가는 저장하지 않는다.
        dict(source_type="product_ai", source_key="notes", model_name="m", prompt_version="v"),
        # AI 평가는 모델·프롬프트 버전이 필요하다(Stub 결과를 실제 AI 평가로 저장하지 않기 위함).
        dict(source_type="product_ai", source_key="notes", sweet=6),
        dict(source_type="product_ai", source_key="notes", model_name="m", prompt_version="v", sweet=11),
        # 리뷰 기반 평가는 반드시 리뷰에 연결된다.
        dict(source_type="short_review", sweet=3),
    ]
    for values in cases:
        with pg_sessions() as db:
            db.add(FlavorObservation(id=uuid.uuid4(), product_id="p1", evidence={}, **values))
            with pytest.raises(IntegrityError):
                db.commit()
    with pg_sessions() as db:
        db.add(ProductReview(id=uuid.uuid4(), user_id=user_id, product_id="p1", review_type="short", body="본문",
                             analysis_status="not_required", content_version=1, analysis_attempts=0))
        with pytest.raises(IntegrityError):
            db.commit()
    with pg_sessions() as db:
        review = ProductReview(id=uuid.uuid4(), user_id=user_id, product_id="p1", review_type="short",
                               analysis_status="not_required", content_version=1, analysis_attempts=0)
        db.add(review)
        db.commit()
        # 리뷰 평가의 product_id는 리뷰의 상품과 같아야 한다.
        db.add(FlavorObservation(id=uuid.uuid4(), product_id="p2", review_id=review.id, source_type="short_review",
                                 sweet=1, evidence={}))
        with pytest.raises(IntegrityError):
            db.commit()


def test_migration_matches_models_and_roundtrips(pg_sessions):
    with pg_sessions.begin() as db:
        inspector = inspect(db.connection())
        for table in ("product_reviews", "flavor_observations"):
            db_columns = {c["name"]: c["nullable"] for c in inspector.get_columns(table)}
            model_columns = {c.name: c.nullable for c in Base.metadata.tables[table].columns}
            assert db_columns == model_columns, table
        db_indexes = {i["name"] for i in inspector.get_indexes("flavor_observations")}
        assert {"ix_flavor_observations_product", "uq_flavor_observations_product_ai"} <= db_indexes
        config = Config("alembic.ini")
        config.attributes["connection"] = db.connection()
        command.downgrade(config, "0002_products")
        assert db.scalar(text("SELECT to_regclass('product_reviews')")) is None
        assert db.scalar(text("SELECT count(*) FROM users WHERE id='sentinel'")) == 1
        command.upgrade(config, "head")
        assert db.scalar(text("SELECT to_regclass('flavor_observations')")) is not None


# ── 긴 리뷰 분석 작업자 ──────────────────────────────────────────────────
QUEUE_SETTINGS = ReviewSettings(_env_file=None, review_analysis_max_attempts=2, review_analysis_backoff_seconds=60,
                                review_analysis_lease_seconds=300)


class FakeAnalyzer:
    def __init__(self, *outcomes, on_call=None):
        self.outcomes = list(outcomes)
        self.on_call = on_call
        self.seen = []

    def analyze(self, body, category=None):
        self.seen.append((body, category))
        if self.on_call:
            self.on_call()
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        scores = {axis: None for axis in AXES}
        scores.update(outcome)
        return AnalysisResult(scores=scores, evidence={k: "근거" for k in outcome if outcome[k] is not None},
                              model_name="claude-opus-5-5")


def write_long(client, auth, body="달콤한 꿀과 바닐라, 은은한 오크"):
    return client.post("/v1/products/p1/reviews", json={"type": "long", "body": body}, headers=auth).json()


def review_state(pg_sessions, review_id):
    # later: 재시도 대기 중(미래 시각). 앱 서버와 DB 시계가 몇 ms 어긋나도 깨지지 않게 5초 여유를 둔다.
    with pg_sessions() as db:
        return db.execute(text("SELECT analysis_status, analysis_attempts, analysis_error_code, "
                               "analysis_available_at > now() + interval '5 seconds' AS later, analysis_available_at IS NULL AS idle "
                               "FROM product_reviews WHERE id=:id"), {"id": review_id}).one()


def test_worker_analyzes_pending_long_reviews(client, pg_sessions):
    _, a = make_user(pg_sessions, "worker_a")
    _, b = make_user(pg_sessions, "worker_b")
    first = write_long(client, a)
    second = write_long(client, b, "향에 대해서는 잘 모르겠지만 즐거웠어요")
    analyzer = FakeAnalyzer({"sweet": 7, "oak_vanilla": 6}, {})
    report = run_batch(pg_sessions, analyzer, QUEUE_SETTINGS)
    assert (report.claimed, report.succeeded, report.no_flavor) == (2, 1, 1)
    assert analyzer.seen[0] == ("달콤한 꿀과 바닐라, 은은한 오크", "위스키")

    mine = client.get("/v1/products/p1/reviews/me", headers=a).json()
    assert mine["analysis"]["status"] == "succeeded" and mine["analysis"]["attempts"] == 1
    assert mine["scores"]["sweet"] == 7
    other = client.get("/v1/products/p1/reviews/me", headers=b).json()
    assert other["analysis"]["status"] == "no_flavor" and other["body"] == "향에 대해서는 잘 모르겠지만 즐거웠어요"
    flavor = client.get("/v1/products/p1/flavor").json()
    assert axis(flavor, "sweet")["count"] == 1 and flavor["user_review_count"] == 1 and flavor["review_count"] == 2
    with pg_sessions() as db:
        row = db.execute(text("SELECT model_name, prompt_version, evidence->>'sweet', input_hash "
                              "FROM flavor_observations WHERE review_id=:id"), {"id": first["id"]}).one()
    assert row[0] == "claude-opus-5-5" and row[1] == "review-flavor-v2" and row[2] == "근거" and len(row[3]) == 64
    assert review_state(pg_sessions, second["id"]).idle
    assert run_batch(pg_sessions, FakeAnalyzer(), QUEUE_SETTINGS).claimed == 0


def test_transient_failures_back_off_then_stop_for_user_retry(client, pg_sessions):
    _, auth = make_user(pg_sessions, "retry_user")
    review = write_long(client, auth)
    rate_limited = AnalysisError("llm_rate_limited", retryable=True)

    assert run_batch(pg_sessions, FakeAnalyzer(rate_limited), QUEUE_SETTINGS).failed == 1
    state = review_state(pg_sessions, review["id"])
    assert (state[0], state[1], state[2], state.later) == ("failed", 1, "llm_rate_limited", True)
    assert run_batch(pg_sessions, FakeAnalyzer(), QUEUE_SETTINGS).claimed == 0  # 백오프 중

    with pg_sessions.begin() as db:
        db.execute(text("UPDATE product_reviews SET analysis_available_at = now() - interval '1 second'"))
    assert run_batch(pg_sessions, FakeAnalyzer(rate_limited), QUEUE_SETTINGS).failed == 1
    state = review_state(pg_sessions, review["id"])
    assert (state[0], state[1], state.idle) == ("failed", 2, True)  # 최대 시도 도달 → 자동 재시도 없음

    mine = client.get("/v1/products/p1/reviews/me", headers=auth).json()
    assert mine["analysis"]["error_code"] == "llm_rate_limited" and mine["body"] == review["body"]
    retried = client.post("/v1/products/p1/reviews/me/analysis/retry", headers=auth)
    assert retried.status_code == 202 and retried.json()["analysis"] == {
        "status": "pending", "attempts": 0, "error_code": None, "analyzed_at": None}
    assert client.post("/v1/products/p1/reviews/me/analysis/retry", headers=auth).json()["error"]["code"] == "analysis_not_retryable"
    assert run_batch(pg_sessions, FakeAnalyzer({"fruity": 4}), QUEUE_SETTINGS).succeeded == 1


def test_permanent_failure_waits_for_user_and_retry_rules(client, pg_sessions):
    _, auth = make_user(pg_sessions, "perm_user")
    review = write_long(client, auth)
    run_batch(pg_sessions, FakeAnalyzer(AnalysisError("llm_refusal", retryable=False)), QUEUE_SETTINGS)
    state = review_state(pg_sessions, review["id"])
    assert (state[0], state[2], state.idle) == ("failed", "llm_refusal", True)

    _, short_auth = make_user(pg_sessions, "short_retry")
    client.post("/v1/products/p1/reviews", json=short(sweet=1), headers=short_auth)
    assert client.post("/v1/products/p1/reviews/me/analysis/retry", headers=short_auth).status_code == 409
    _, nobody = make_user(pg_sessions, "no_review")
    assert client.post("/v1/products/p1/reviews/me/analysis/retry", headers=nobody).status_code == 404
    assert client.post("/v1/products/p1/reviews/me/analysis/retry").status_code == 401


def test_edit_during_analysis_discards_the_stale_result(client, pg_sessions):
    _, auth = make_user(pg_sessions, "editor")
    review = write_long(client, auth, "처음 본문: 스모키한 피트가 강해요")

    def edit():
        client.put("/v1/products/p1/reviews/me", json={"type": "long", "body": "고친 본문: 상큼한 산미"}, headers=auth)

    report = run_batch(pg_sessions, FakeAnalyzer({"peat_smoky": 9}, on_call=edit), QUEUE_SETTINGS)
    assert report.stale == 1 and report.succeeded == 0
    assert axis(client.get("/v1/products/p1/flavor").json(), "peat_smoky")["count"] == 0
    assert client.get("/v1/products/p1/reviews/me", headers=auth).json()["analysis"]["status"] == "pending"
    analyzer = FakeAnalyzer({"acidity": 8})
    assert run_batch(pg_sessions, analyzer, QUEUE_SETTINGS).succeeded == 1
    assert analyzer.seen[0][0] == "고친 본문: 상큼한 산미"
    assert review_state(pg_sessions, review["id"])[1] == 1


def test_configuration_error_releases_jobs_without_spending_attempts(client, pg_sessions):
    _, a = make_user(pg_sessions, "cfg_a")
    _, b = make_user(pg_sessions, "cfg_b")
    first, second = write_long(client, a), write_long(client, b)
    with pytest.raises(AnalyzerUnavailable):
        run_batch(pg_sessions, FakeAnalyzer(AnalyzerUnavailable("AuthenticationError")), QUEUE_SETTINGS)
    for review in (first, second):
        state = review_state(pg_sessions, review["id"])
        assert (state[0], state[1], state.later) == ("pending", 0, False)


def test_stale_processing_is_reclaimed_and_skip_locked_prevents_double_claims(client, pg_sessions):
    _, auth = make_user(pg_sessions, "lease_user")
    review = write_long(client, auth)
    with pg_sessions() as db:
        assert len(service.claim_analysis_jobs(db, 10, QUEUE_SETTINGS)) == 1  # 작업자가 가져간 뒤 중단됨
    assert run_batch(pg_sessions, FakeAnalyzer(), QUEUE_SETTINGS).claimed == 0  # 임대 중
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE product_reviews SET analysis_available_at = now() - interval '1 second'"))

    with pg_sessions() as holder:  # 다른 작업자가 행을 잡고 있는 동안에는 건너뛴다
        holder.execute(text("SELECT id FROM product_reviews FOR UPDATE"))
        with pg_sessions() as db:
            assert service.claim_analysis_jobs(db, 10, QUEUE_SETTINGS) == []
        holder.rollback()

    assert run_batch(pg_sessions, FakeAnalyzer({"finish": 6}), QUEUE_SETTINGS).succeeded == 1
    assert review_state(pg_sessions, review["id"])[:2] == ("succeeded", 2)

    # 마지막 시도까지 임대가 만료되면 timeout 실패로 멈춘다.
    _, other = make_user(pg_sessions, "lease_last")
    late = write_long(client, other)
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE product_reviews SET analysis_status='processing', analysis_attempts=2, "
                        "analysis_available_at = now() - interval '1 second' WHERE id=:id"), {"id": late["id"]})
    assert run_batch(pg_sessions, FakeAnalyzer(), QUEUE_SETTINGS).claimed == 0
    state = review_state(pg_sessions, late["id"])
    assert (state[0], state[2], state.idle) == ("failed", "analysis_timeout", True)


# ── 상품 AI 향미 점수 적재 ───────────────────────────────────────────────
DESCRIPTION = "Honeyed and sweet with a big, peaty smoke and a long finish."


def flavor_file(tmp_path, flavors, description=DESCRIPTION, product_id="p1"):
    path = tmp_path / "flavor.json"
    path.write_text(json.dumps({
        "version": "test-v1", "source_key": "description", "model_name": "claude-test (session)",
        "prompt_version": "manual-test", "items": [{"product_id": product_id, "input_hash": service.body_hash(description),
                                                    "flavors": flavors}]}), encoding="utf-8")
    return path


def set_description(pg_sessions, text_value, product_id="p1"):
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE products SET description=:d WHERE id=:id"), {"d": text_value, "id": product_id})


def test_import_product_ai_scores_is_idempotent_and_joins_the_aggregate(client, pg_sessions, tmp_path):
    set_description(pg_sessions, DESCRIPTION)
    path = flavor_file(tmp_path, [{"axis": "sweet", "score": 6, "evidence": "Honeyed and sweet"},
                                  {"axis": "peat_smoky", "score": 8, "evidence": "a big, peaty smoke"}])
    assert import_flavor_file(path, pg_sessions, dry_run=True)["inserted"] == 1
    with pg_sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM flavor_observations")) == 0
    assert import_flavor_file(path, pg_sessions)["inserted"] == 1
    assert import_flavor_file(path, pg_sessions)["unchanged"] == 1

    _, auth = make_user(pg_sessions, "with_ai")
    client.post("/v1/products/p1/reviews", json=short(sweet=8), headers=auth)
    flavor = client.get("/v1/products/p1/flavor").json()
    assert axis(flavor, "sweet") == {"axis": "sweet", "label": "단맛", "average": 7.0, "count": 2}
    assert axis(flavor, "peat_smoky")["count"] == 1
    assert flavor["ai_evaluation_count"] == 1 and flavor["includes_ai"] is True and flavor["user_review_count"] == 1
    with pg_sessions() as db:
        row = db.execute(text("SELECT model_name, prompt_version, evidence->>'peat_smoky' FROM flavor_observations "
                              "WHERE source_type='product_ai'")).one()
    assert tuple(row) == ("claude-test (session)", "manual-test", "a big, peaty smoke")

    # 점수가 바뀌면 같은 행을 교체한다(평가 수 그대로).
    changed = flavor_file(tmp_path, [{"axis": "sweet", "score": 4, "evidence": "Honeyed and sweet"}])
    assert import_flavor_file(changed, pg_sessions)["updated"] == 1
    flavor = client.get("/v1/products/p1/flavor").json()
    assert axis(flavor, "sweet")["average"] == 6.0 and axis(flavor, "peat_smoky")["count"] == 0
    assert flavor["ai_evaluation_count"] == 1


def test_import_skips_changed_descriptions_and_rejects_ungrounded_evidence(client, pg_sessions, tmp_path):
    set_description(pg_sessions, DESCRIPTION)
    stale = flavor_file(tmp_path, [{"axis": "sweet", "score": 6, "evidence": "Honeyed and sweet"}],
                        description="an older description")
    report = import_flavor_file(stale, pg_sessions)
    assert report["description_changed"] == 1 and report["problems"][0]["reason"] == "description_changed"

    bad = flavor_file(tmp_path, [{"axis": "fruity", "score": 6, "evidence": "ripe cherries"}])
    with pytest.raises(InvalidFlavorFile):
        import_flavor_file(bad, pg_sessions)
    assert import_flavor_file(flavor_file(tmp_path, []), pg_sessions)["skipped"] == 1
    assert import_flavor_file(flavor_file(tmp_path, [], product_id="gone"), pg_sessions)["product_unavailable"] == 1
    with pg_sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM flavor_observations")) == 0
    with pytest.raises(ValueError):
        with pg_sessions() as db:
            service.put_product_ai_observation(db, "p1", "description", {"sweet": 11}, model_name="m",
                                               prompt_version="v", input_hash="0" * 64)


# ── 상품 기반 추천 API ───────────────────────────────────────────────────
def test_recommendations_api(client, pg_sessions, tmp_path):
    with pg_sessions.begin() as db:
        for pid, name, category in [("p3", "Peated Twin", "위스키"), ("p4", "Smoky Beer", "맥주"), ("p5", "Sweet Wine", "와인")]:
            db.execute(text("INSERT INTO products(id,name,category,source) VALUES (:i,:n,:c,'test')"),
                       {"i": pid, "n": name, "c": category})
    for pid, scores in [("p1", dict(peat_smoky=9, finish=8, sweet=3)), ("p3", dict(peat_smoky=8, finish=7, sweet=3)),
                        ("p4", dict(peat_smoky=8, finish=6, sweet=2)), ("p5", dict(sweet=9, fruity=8, acidity=5))]:
        add_product_ai(pg_sessions, pid, **scores)
    users = [make_user(pg_sessions, f"rec{i}")[1] for i in range(3)]
    for auth_header in users:
        client.post("/v1/products/p3/reviews", json=short(peat_smoky=8, finish=7, sweet=3), headers=auth_header)

    body = client.get("/v1/products/p1/recommendations").json()
    assert body["status"] == "ok" and body["base"]["known_axes"] == 3 and body["base"]["includes_ai"] is True
    ids = [item["product"]["id"] for item in body["items"]]
    assert ids == ["p3", "p4"]                       # 리뷰 3개인 p3 우선, 단맛 와인 p5는 피트 정보가 없어 제외
    first, second = body["items"]
    assert all("rank_score" in item for item in body["items"])
    assert first["rank_score"] >= second["rank_score"]
    assert first["insufficient_reviews"] is False and first["user_review_count"] == 3 and first["includes_ai"] is True
    assert second["cross_category"] is True and second["insufficient_reviews"] is True
    assert first["reasons"][0]["axis"] in {"peat_smoky", "finish", "sweet"} and first["reason_text"].endswith("수준이 비슷해요")
    assert first["reasons"][0]["base_level"] in {"높음", "보통", "낮음"} and "candidate_level" in first["reasons"][0]
    assert body["settings"] == {"min_common_axes": 3, "min_user_reviews": 3, "min_similarity": 0.8}

    assert client.get("/v1/products/p2/recommendations").json()["status"] == "insufficient_flavor_data"
    assert client.get("/v1/products/gone/recommendations").status_code == 404
    assert client.get("/v1/products/p1/recommendations", params={"limit": 31}).status_code == 422


# ── 내보낸 데이터셋 적재 ─────────────────────────────────────────────────
AXIS_HEADER = ",".join(AXES)


def write_export(tmp_path, *, flavor_override=None):
    d = tmp_path / "export"
    d.mkdir(exist_ok=True)
    (d / "products.csv").write_text(
        "﻿product_id,name,name_orig,category,style,style_orig,country,region,abv,abv_estimated,vintage,wine_key,description,source,image_url,image_source\n"
        "p1,Test Whisky 12,\"Test Whisky 12, 40%\",위스키,싱글몰트 스카치,Single Malt Scotch,스코틀랜드,아일라,40.0,False,,,,test,https://img/p1.jpg,connosr\n"
        "ws_new,New Wine,New Wine,와인,레드 블렌드,Red Blend,스페인,,13.5,True,2019,newwine,,winesensed,,\n",
        encoding="utf-8")
    (d / "reviews.csv").write_text(
        "﻿review_id,product_id,source,text_type,lang,text,source_url,rating\n"
        "seed_p1,p1,test,expert_review,en,Peaty and sweet with a long finish.,,\n"
        "ext_1,p1,connosr,user_review,en,Very smoky and sweet.,https://x/1,88\n"
        "ext_2,p1,connosr,user_review,en,Smoke everywhere.,https://x/2,90\n"
        "ws_new_1,ws_new,vivino_winesensed,user_review,en,Fruity and fresh.,,\n"
        "ws_new_2,ws_new,vivino_winesensed,user_review,en,Nothing to say about taste.,,\n",
        encoding="utf-8")
    def row(rid, **v):
        return rid + "," + ",".join(str(v.get(a, "")) for a in AXES) + ",claude-haiku-5-5,v3"
    (d / "review_scores.csv").write_text(
        f"﻿review_id,{AXIS_HEADER},model,prompt_version\n" + "\n".join([
            row("seed_p1", sweet=6, peat_smoky=8, finish=7), row("ext_1", sweet=8, peat_smoky=9),
            row("ext_2", peat_smoky=10), row("ws_new_1", fruity=7, acidity=6), row("ws_new_2")]) + "\n", encoding="utf-8")
    def frow(pid, n, means):
        cells = []
        for a in AXES:
            vals = means.get(a, [])
            cells += [f"{round(sum(vals) / len(vals), 2)}" if vals else "", str(len(vals))]
        return f"{pid},{n}," + ",".join(cells) + f",{sum(1 for a in AXES if means.get(a))}"
    means = {"p1": {"sweet": [6, 8], "peat_smoky": [8, 9, 10], "finish": [7]}, "ws_new": {"fruity": [7], "acidity": [6]}}
    if flavor_override:
        means["p1"]["sweet"] = flavor_override
    header = "product_id,n_reviews," + ",".join(f"{a},{a}_n" for a in AXES) + ",axes_filled"
    (d / "product_flavor.csv").write_text("﻿" + header + "\n" + frow("p1", 3, means["p1"]) + "\n" + frow("ws_new", 2, means["ws_new"]) + "\n",
                                          encoding="utf-8")
    return d


def test_import_export_replaces_data_and_deactivates_others(client, pg_sessions, tmp_path):
    add_product_ai(pg_sessions, "p2", key="old_manual", sweet=3)          # 기존 점수는 비워진다
    d = write_export(tmp_path)
    dry = import_export(d, pg_sessions, dry_run=True)
    assert dry["inserted_products"] == 1 and dry["updated_products"] == 1
    with pg_sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM external_reviews")) == 0
        assert db.scalar(text("SELECT count(*) FROM flavor_observations")) == 1

    kept = import_export(d, pg_sessions)                                               # 기본: 파일 밖 상품은 그대로
    assert "deactivated_products" not in kept
    with pg_sessions() as db:
        assert db.scalar(text("SELECT is_active FROM products WHERE id='p2'")) is True
    report = import_export(d, pg_sessions, deactivate_missing=True)
    assert report["deleted_observations"] == 4 and report["deactivated_products"] == 1   # p2 (gone은 원래 비활성)
    assert report["external_reviews"] == 5 and report["reviews_without_scores"] == 1
    assert report["observations_product_ai"] == 1 and report["observations_external_review"] == 3
    with pg_sessions() as db:
        assert db.scalar(text("SELECT is_active FROM products WHERE id='p2'")) is False
        row = db.execute(text("SELECT name, name_orig, variety, style_orig, abv_estimated, image_url, is_active, search_text "
                              "FROM products WHERE id='p1'")).one()
        assert row.name == "Test Whisky 12" and row.name_orig == "Test Whisky 12, 40%" and row.variety == "싱글몰트 스카치"
        assert row.style_orig == "Single Malt Scotch" and row.abv_estimated is False and row.is_active and "test" in row.search_text.split()
        new = db.execute(text("SELECT vintage, wine_key, abv_estimated, source FROM products WHERE id='ws_new'")).one()
        assert tuple(new) == (2019, "newwine", True, "winesensed")
        assert db.scalar(text("SELECT source_rating FROM external_reviews WHERE id='ext_1'")) == 88
    flavor = client.get("/v1/products/p1/flavor").json()
    assert axis(flavor, "sweet")["average"] == 7.0 and axis(flavor, "sweet")["count"] == 2
    assert axis(flavor, "peat_smoky") == {"axis": "peat_smoky", "label": "피트·스모키", "average": 9.0, "count": 3}
    assert flavor["user_review_count"] == 2 and flavor["ai_evaluation_count"] == 1      # 외부 사용자 리뷰는 리뷰 수에 포함
    assert flavor["review_count"] == 0  # 앱에서 작성한 리뷰가 없으므로 목록도 비어 있음
    assert flavor["app_scored_review_count"] == 0 and flavor["external_scored_review_count"] == 2
    assert client.get("/v1/products/p1/reviews").json()["items"] == []
    assert client.get("/v1/products/p2/flavor").status_code == 404                     # 비활성 상품
    assert import_export(d, pg_sessions)["external_reviews"] == 5                      # 다시 적재해도 중복 없음
    with pg_sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM flavor_observations")) == 4


def test_import_export_rejects_bad_files_and_protects_user_reviews(client, pg_sessions, tmp_path):
    with pytest.raises(InvalidExport, match="does not match"):
        import_export(write_export(tmp_path, flavor_override=[1, 1]), pg_sessions)
    _, auth = make_user(pg_sessions, "keep_me")
    client.post("/v1/products/p1/reviews", json=short(sweet=5), headers=auth)
    with pytest.raises(InvalidExport, match="app user reviews"):
        import_export(write_export(tmp_path), pg_sessions)
    with pg_sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM product_reviews")) == 1
    assert import_export(write_export(tmp_path), pg_sessions, delete_user_reviews=True)["deleted_user_reviews"] == 1
