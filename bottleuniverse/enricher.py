"""⑤ 미등록 술 웹 폴백 — Claude 웹서치로 실시간 정보를 구조화한다.

데이터셋에 없는 술(MISS, 단 추출은 양호)일 때만 호출된다. Claude에 web_search
서버 도구를 붙여 조사시키고, 마지막에 emit_product(클라이언트 도구)로 공통 스키마
JSON을 받는다. 결과는 pipeline에서 캐시 write-back + 인덱스 증분 추가된다.

주의: 실제 API 호출은 ANTHROPIC_API_KEY + 네트워크 필요. 파싱 로직은 가짜 client로
검증 가능하도록 분리돼 있다.
"""
from __future__ import annotations
import os

from .config import ENRICH_MODEL
from .models import Product, LabelExtraction
from .normalize import norm_age

# 서버 실행형 웹서치 도구 (docs: web_search_20250305)
WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 4}

# 조사 결과를 공통 스키마로 받는 클라이언트 도구
EMIT_PRODUCT_TOOL = {
    "name": "emit_product",
    "description": "웹 조사로 확인한 술 정보를 구조화해 반환. 확인 불가면 found=false.",
    "input_schema": {
        "type": "object",
        "properties": {
            "found": {"type": "boolean", "description": "해당 술을 웹에서 확인했는지"},
            "name": {"type": ["string", "null"], "description": "정식 제품명"},
            "producer": {"type": ["string", "null"], "description": "증류소/와이너리/브루어리/양조장"},
            "category": {"type": ["string", "null"],
                         "enum": ["위스키", "와인", "맥주", "사케", "기타", None]},
            "country": {"type": ["string", "null"]},
            "region": {"type": ["string", "null"]},
            "abv": {"type": ["number", "null"], "description": "도수 %"},
            "age": {"type": ["integer", "null"], "description": "숙성년수"},
            "vintage": {"type": ["integer", "null"], "description": "빈티지 연도"},
            "price_usd": {"type": ["number", "null"], "description": "대략 시세(USD)"},
            "rarity": {"type": ["string", "null"], "description": "희소가치 서술(예: 한정/단종/일반유통)"},
            "description": {"type": ["string", "null"], "description": "간단 설명"},
            "confidence": {"type": "number", "description": "웹 조사 확신도 0~1"},
        },
        "required": ["found", "name", "producer", "category", "abv",
                     "age", "vintage", "confidence"],
    },
}


def _query(ex: LabelExtraction) -> str:
    bits = [ex.producer, ex.expression,
            (f"{norm_age(ex.age)}년" if norm_age(ex.age) else None),
            (str(norm_age(ex.vintage)) if norm_age(ex.vintage) else None),
            (f"{ex.abv}%" if ex.abv else None)]
    label = " ".join(b for b in bits if b) or "(정보 부족)"
    return (f"다음 술병 라벨 정보를 웹에서 조사해줘: '{label}'. "
            "생산자·주종·원산지·도수·숙성년수/빈티지·대략 시세·희소가치를 확인하고, "
            "마지막에 반드시 emit_product 도구로 구조화해 반환해. "
            "실제로 확인되지 않으면 found=false로.")


class WebEnricher:
    """Claude 웹서치 기반 미등록 술 조회."""
    name = "web-search"

    def __init__(self, client=None, model: str | None = None,
                 api_key: str | None = None, max_tokens: int = 1200,
                 max_turns: int = 6):
        self.model = model or ENRICH_MODEL
        self.max_tokens = max_tokens
        self.max_turns = max_turns
        if client is not None:
            self.client = client
        else:
            from anthropic import Anthropic
            self.client = Anthropic(api_key=api_key)

    def enrich(self, ex: LabelExtraction) -> Product | None:
        messages = [{"role": "user", "content": _query(ex)}]
        try:
            for _ in range(self.max_turns):
                resp = self.client.messages.create(
                    model=self.model, max_tokens=self.max_tokens,
                    tools=[WEB_SEARCH_TOOL, EMIT_PRODUCT_TOOL],
                    messages=messages,
                )
                emit = next((b.input for b in resp.content
                             if getattr(b, "type", None) == "tool_use"
                             and getattr(b, "name", None) == "emit_product"), None)
                if emit is not None:
                    return self._to_product(emit, ex)
                # 긴 검색 턴은 pause_turn → 그대로 재전송해 계속
                if getattr(resp, "stop_reason", None) == "pause_turn":
                    messages.append({"role": "assistant", "content": resp.content})
                    continue
                break                              # emit 없이 종료 → 미확인
        except Exception as e:
            print(f"[WebEnricher] 조회 실패: {e}")
        return None

    def _to_product(self, d: dict, ex: LabelExtraction) -> Product | None:
        if not d.get("found"):
            return None
        name = d.get("name") or " ".join(
            x for x in [ex.producer, ex.expression] if x) or "(미상)"
        attrs = {"producer": d.get("producer") or ex.producer,
                 "age": d.get("age"), "vintage": d.get("vintage"),
                 "abv": d.get("abv"), "cask": ex.cask,
                 "price_usd": d.get("price_usd"), "rarity": d.get("rarity"),
                 "web_confidence": d.get("confidence")}
        return Product(
            id=f"web_{abs(hash(name)) % 10**6}", source="web_ondemand",
            name=name, brand=attrs["producer"] or "",
            category=d.get("category") or "기타",
            abv=d.get("abv"), price_usd=d.get("price_usd"),
            country=d.get("country") or "", region=d.get("region") or "",
            description=d.get("description") or "(web-derived)",
            attributes=attrs)


def default_enricher():
    """ANTHROPIC_API_KEY 있으면 WebEnricher, 없으면 None(폴백 비활성)."""
    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            return WebEnricher()
        except Exception as e:
            print(f"[enricher] 초기화 실패: {e}")
    return None
