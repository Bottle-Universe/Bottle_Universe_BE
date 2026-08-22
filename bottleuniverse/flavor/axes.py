"""15개 향미 축의 단일 원천(single source of truth).

여기 정의만 바꾸면 프롬프트·툴 스키마·결측 채움·배열화가 일괄로 따라온다.
- AXES     : 축 순서(임베딩 배열의 열 순서와 동일하게 고정)
- LABELS   : 한글 라벨(표시용)
- ANCHORS  : 0점 ↔ 10점 기준 서술 — 프롬프트에 실어 채점 편차를 줄인다
- BASELINES: 주종별 전형 프로파일(0~10) — 미언급 축을 0 대신 이 값으로 채운다
- SCORE_MIN/MAX: 점수 척도(0~10 정수)
"""
from __future__ import annotations

# 배열 열 순서 = 이 리스트 순서. 절대 임의로 바꾸지 말 것(학습된 임베더와 어긋남).
AXES: list[str] = [
    "sweetness", "acidity", "umami", "tannin", "body",
    "carbonation", "alcohol_burn", "finish", "fruity", "floral_herbal",
    "nutty_roast", "woody_vanilla", "spicy", "yeasty_earthy", "peaty_smoky",
]

SCORE_MIN = 0
SCORE_MAX = 10

LABELS: dict[str, str] = {
    "sweetness": "단맛", "acidity": "산미", "umami": "감칠맛", "tannin": "탄닌",
    "body": "바디", "carbonation": "탄산", "alcohol_burn": "알코올 감",
    "finish": "피니시(여운)", "fruity": "과일향", "floral_herbal": "꽃·허브향",
    "nutty_roast": "견과·로스팅", "woody_vanilla": "오크·바닐라", "spicy": "스파이시",
    "yeasty_earthy": "효모·흙내음", "peaty_smoky": "피트·스모키",
}

# 0점 ↔ 10점 앵커. 프롬프트에서 각 축의 척도 기준을 잡아 채점 일관성을 높인다.
ANCHORS: dict[str, tuple[str, str]] = {
    "sweetness": ("드라이함", "매우 달콤함"),
    "acidity": ("산미 없음", "매우 새콤·상큼함"),
    "umami": ("감칠맛 없음", "진한 감칠맛·구수함"),
    "tannin": ("떫음 없음", "매우 떫고 견고함"),
    "body": ("매우 가벼움", "매우 무겁고 진함"),
    "carbonation": ("탄산 없음(스틸)", "강한 탄산·기포감"),
    "alcohol_burn": ("알코올 자극 없음", "강한 알코올 화끈함"),
    "finish": ("여운 짧음", "여운 매우 김"),
    "fruity": ("과일향 없음", "풍부한 과일향"),
    "floral_herbal": ("꽃·허브향 없음", "뚜렷한 꽃·허브향"),
    "nutty_roast": ("견과·로스팅 없음", "진한 견과·로스팅·커피"),
    "woody_vanilla": ("오크 없음", "진한 오크·바닐라·캐러멜"),
    "spicy": ("스파이시함 없음", "강한 향신료·후추감"),
    "yeasty_earthy": ("효모·흙내음 없음", "뚜렷한 효모·흙·이스트"),
    "peaty_smoky": ("피트·스모키 없음", "강한 피트·훈연·요오드"),
}

# 주종별 전형 프로파일(0~10). '미언급'을 0으로 두면 정보없음과 특성없음이 뭉개지므로,
# 임베딩용 배열을 만들 때 언급 안 된 축은 해당 주종의 이 값으로 채운다.
# (러프한 사전 지식 — 골드셋으로 후속 튜닝 대상)
BASELINES: dict[str, dict[str, int]] = {
    "whisky": {"sweetness": 3, "acidity": 1, "umami": 1, "tannin": 1, "body": 6,
               "carbonation": 0, "alcohol_burn": 7, "finish": 7, "fruity": 4, "floral_herbal": 2,
               "nutty_roast": 4, "woody_vanilla": 6, "spicy": 4, "yeasty_earthy": 1, "peaty_smoky": 2},
    "wine": {"sweetness": 3, "acidity": 6, "umami": 2, "tannin": 5, "body": 5,
             "carbonation": 0, "alcohol_burn": 3, "finish": 5, "fruity": 6, "floral_herbal": 4,
             "nutty_roast": 1, "woody_vanilla": 3, "spicy": 2, "yeasty_earthy": 2, "peaty_smoky": 0},
    "beer": {"sweetness": 3, "acidity": 2, "umami": 2, "tannin": 1, "body": 4,
             "carbonation": 7, "alcohol_burn": 2, "finish": 4, "fruity": 3, "floral_herbal": 3,
             "nutty_roast": 3, "woody_vanilla": 1, "spicy": 2, "yeasty_earthy": 5, "peaty_smoky": 0},
    "sake": {"sweetness": 4, "acidity": 3, "umami": 5, "tannin": 0, "body": 4,
             "carbonation": 1, "alcohol_burn": 3, "finish": 4, "fruity": 5, "floral_herbal": 4,
             "nutty_roast": 1, "woody_vanilla": 1, "spicy": 1, "yeasty_earthy": 4, "peaty_smoky": 0},
}

# 한글 주종 라벨 → baseline 키 (LabelExtraction/데이터셋과 호환)
CATEGORY_ALIASES: dict[str, str] = {
    "위스키": "whisky", "증류주": "whisky", "whisky": "whisky", "whiskey": "whisky",
    "와인": "wine", "wine": "wine",
    "맥주": "beer", "beer": "beer",
    "사케": "sake", "sake": "sake", "청주": "sake",
}


def canon_category(category: str | None) -> str | None:
    """임의 표기(한/영) → baseline 키. 모르면 None."""
    if not category:
        return None
    return CATEGORY_ALIASES.get(category.strip().lower()) or CATEGORY_ALIASES.get(category.strip())


def neutral_profile() -> dict[str, int]:
    """주종을 모를 때 쓰는 중립 baseline — 전 주종 baseline의 평균(반올림)."""
    out: dict[str, int] = {}
    for ax in AXES:
        vals = [BASELINES[c][ax] for c in BASELINES]
        out[ax] = round(sum(vals) / len(vals))
    return out


def baseline_for(category: str | None) -> dict[str, int]:
    """주종 baseline 프로파일. 모르면 중립 프로파일."""
    key = canon_category(category)
    return dict(BASELINES[key]) if key else neutral_profile()
