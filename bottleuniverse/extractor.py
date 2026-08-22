"""① 라벨 인식 — pluggable 인터페이스.

- StubExtractor       : 비전 모델 없이 hint(dict)를 추출 결과로 통과(개발/테스트).
- VisionLLMExtractor  : Claude API로 이미지 → 구조화 JSON 추출(실제 구현).

서버/프론트는 이 인터페이스에만 의존하므로, 익스트랙터 교체로 실동작 전환된다.
"""
from __future__ import annotations
import base64
import json
import os
from typing import Protocol

from .models import LabelExtraction


class LabelExtractor(Protocol):
    def extract(self, image_bytes: bytes | None = None,
                hint: dict | None = None) -> LabelExtraction:
        ...


class StubExtractor:
    """실제 비전 모델 자리. hint(dict)를 그대로 추출 결과로 통과시킨다."""
    name = "stub"

    def extract(self, image_bytes: bytes | None = None,
                hint: dict | None = None) -> LabelExtraction:
        return LabelExtraction.from_dict(hint or {})


# ── Claude Vision 익스트랙터 ─────────────────────────────────────────────
def _media_type(b: bytes) -> str:
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "image/jpeg"


# tool 기반 structured output — 모델이 이 스키마에 맞춰 JSON을 낸다.
EXTRACT_TOOL = {
    "name": "emit_label",
    "description": "술병 라벨에서 읽은 정보를 구조화해 반환한다. "
                   "라벨에 없는 값은 반드시 null.",
    "input_schema": {
        "type": "object",
        "properties": {
            "producer": {"type": ["string", "null"],
                         "description": "증류소/와이너리/브루어리/양조장 또는 브랜드"},
            "expression": {"type": ["string", "null"],
                           "description": "제품명/표현/품종 등 세부 명칭"},
            "age": {"type": ["integer", "null"], "description": "숙성년수(숫자)"},
            "vintage": {"type": ["integer", "null"], "description": "빈티지 연도 4자리"},
            "abv": {"type": ["number", "null"], "description": "도수 %"},
            "cask": {"type": ["string", "null"], "description": "캐스크/오크 종류(있으면)"},
            "category": {"type": ["string", "null"],
                         "enum": ["위스키", "와인", "맥주", "사케", None],
                         "description": "판별 가능하면 주종"},
            "country": {"type": ["string", "null"],
                        "description": "원산지 국가 영문명(예: Scotland, France, Japan). 모르면 null"},
            "confidence": {"type": "number",
                           "description": "라벨 판독 전반 신뢰도 0~1"},
        },
        "required": ["producer", "expression", "age", "vintage",
                     "abv", "cask", "category", "country", "confidence"],
    },
}

_PROMPT = (
    "이 술병 라벨 사진을 읽고 emit_label 도구로 정보를 추출하세요. "
    "라벨에 실제로 보이는 것만 채우고, 보이지 않거나 불확실한 필드는 null로 두세요. "
    "producer는 생산자(증류소/와이너리/브루어리/양조장)나 대표 브랜드명입니다. "
    "country는 원산지 국가 영문명(Scotland/France/Japan 등)입니다. "
    "숙성년수·빈티지·도수는 숫자로. confidence는 전체 판독 확신도(0~1)입니다."
)


class VisionLLMExtractor:
    """Claude API 이미지 → 구조화 라벨 추출.

    기본 모델은 빠르고 저렴한 Haiku(정형 추출에 적합). ANTHROPIC_API_KEY 사용.
    호출/파싱 실패 시 빈 추출(confidence=0)로 떨어져 조회는 MISS 경로를 탄다.
    """
    name = "vision-llm"

    def __init__(self, client=None, model: str | None = None,
                 api_key: str | None = None, max_tokens: int = 512):
        self.model = model or os.getenv("BOTTLE_VLM_MODEL", "claude-haiku-4-5-20251001")
        self.max_tokens = max_tokens
        if client is not None:
            self.client = client
        else:
            from anthropic import Anthropic  # 지연 import: 엔진 무의존성 유지
            self.client = Anthropic(api_key=api_key)  # 없으면 ANTHROPIC_API_KEY 사용

    def extract(self, image_bytes: bytes | None = None,
                hint: dict | None = None) -> LabelExtraction:
        if not image_bytes:                       # 이미지 없으면 hint 폴백(개발용)
            return LabelExtraction.from_dict(hint or {})
        try:
            b64 = base64.standard_b64encode(image_bytes).decode()
            msg = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                tools=[EXTRACT_TOOL],
                tool_choice={"type": "tool", "name": "emit_label"},
                messages=[{"role": "user", "content": [
                    {"type": "image", "source": {
                        "type": "base64",
                        "media_type": _media_type(image_bytes),
                        "data": b64}},
                    {"type": "text", "text": _PROMPT},
                ]}],
            )
            data = next((b.input for b in msg.content
                         if getattr(b, "type", None) == "tool_use"), None)
            if not data:
                raise ValueError("tool_use 블록 없음")
            return LabelExtraction.from_dict(data)
        except Exception as e:                     # 실패 → 빈 추출(MISS 경로)
            print(f"[VisionLLMExtractor] 추출 실패: {e}")
            return LabelExtraction(confidence=0.0)


def default_extractor() -> LabelExtractor:
    """ANTHROPIC_API_KEY 있으면 Claude, 없으면 Stub."""
    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            return VisionLLMExtractor()
        except Exception as e:
            print(f"[extractor] Claude 초기화 실패, Stub 사용: {e}")
    return StubExtractor()
