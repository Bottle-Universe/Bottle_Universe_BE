"""상품 데이터의 국가 표기 → 지구본 국가 코드.

상품 country 값은 한국어 국가명(일부 ISO2 코드)이다. OG 앱 지구본은 world-atlas의
ISO 3166-1 숫자 코드로 국가를 그리므로, 도감은 이 코드 단위로 묶는다.
스코틀랜드·잉글랜드·영국은 지구본에서 하나(826)라서 같은 국가로 합친다.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Country:
    iso: str        # ISO 3166-1 numeric (world-atlas id, 3자리)
    code: str       # ISO 3166-1 alpha-2
    name_ko: str
    name_en: str


COUNTRIES: dict[str, Country] = {c.iso: c for c in (
    Country("020", "AD", "안도라", "Andorra"), Country("032", "AR", "아르헨티나", "Argentina"),
    Country("036", "AU", "호주", "Australia"), Country("040", "AT", "오스트리아", "Austria"),
    Country("044", "BS", "바하마", "Bahamas"), Country("051", "AM", "아르메니아", "Armenia"),
    Country("052", "BB", "바베이도스", "Barbados"), Country("056", "BE", "벨기에", "Belgium"),
    Country("060", "BM", "버뮤다", "Bermuda"), Country("070", "BA", "보스니아헤르체고비나", "Bosnia and Herzegovina"),
    Country("076", "BR", "브라질", "Brazil"), Country("100", "BG", "불가리아", "Bulgaria"),
    Country("116", "KH", "캄보디아", "Cambodia"), Country("124", "CA", "캐나다", "Canada"),
    Country("144", "LK", "스리랑카", "Sri Lanka"), Country("152", "CL", "칠레", "Chile"),
    Country("156", "CN", "중국", "China"), Country("158", "TW", "대만", "Taiwan"),
    Country("170", "CO", "콜롬비아", "Colombia"), Country("188", "CR", "코스타리카", "Costa Rica"),
    Country("191", "HR", "크로아티아", "Croatia"), Country("196", "CY", "키프로스", "Cyprus"),
    Country("203", "CZ", "체코", "Czechia"), Country("208", "DK", "덴마크", "Denmark"),
    Country("214", "DO", "도미니카공화국", "Dominican Republic"), Country("233", "EE", "에스토니아", "Estonia"),
    Country("234", "FO", "페로 제도", "Faroe Islands"), Country("246", "FI", "핀란드", "Finland"),
    Country("250", "FR", "프랑스", "France"), Country("268", "GE", "조지아", "Georgia"),
    Country("275", "PS", "팔레스타인", "Palestine"), Country("276", "DE", "독일", "Germany"),
    Country("300", "GR", "그리스", "Greece"), Country("320", "GT", "과테말라", "Guatemala"),
    Country("344", "HK", "홍콩", "Hong Kong"), Country("348", "HU", "헝가리", "Hungary"),
    Country("352", "IS", "아이슬란드", "Iceland"), Country("356", "IN", "인도", "India"),
    Country("360", "ID", "인도네시아", "Indonesia"), Country("372", "IE", "아일랜드", "Ireland"),
    Country("376", "IL", "이스라엘", "Israel"), Country("380", "IT", "이탈리아", "Italy"),
    Country("388", "JM", "자메이카", "Jamaica"), Country("392", "JP", "일본", "Japan"),
    Country("404", "KE", "케냐", "Kenya"), Country("410", "KR", "대한민국", "South Korea"),
    Country("418", "LA", "라오스", "Laos"), Country("422", "LB", "레바논", "Lebanon"),
    Country("428", "LV", "라트비아", "Latvia"), Country("440", "LT", "리투아니아", "Lithuania"),
    Country("442", "LU", "룩셈부르크", "Luxembourg"), Country("470", "MT", "몰타", "Malta"),
    Country("484", "MX", "멕시코", "Mexico"), Country("498", "MD", "몰도바", "Moldova"),
    Country("504", "MA", "모로코", "Morocco"), Country("528", "NL", "네덜란드", "Netherlands"),
    Country("554", "NZ", "뉴질랜드", "New Zealand"), Country("578", "NO", "노르웨이", "Norway"),
    Country("586", "PK", "파키스탄", "Pakistan"), Country("591", "PA", "파나마", "Panama"),
    Country("604", "PE", "페루", "Peru"), Country("608", "PH", "필리핀", "Philippines"),
    Country("616", "PL", "폴란드", "Poland"), Country("620", "PT", "포르투갈", "Portugal"),
    Country("630", "PR", "푸에르토리코", "Puerto Rico"), Country("642", "RO", "루마니아", "Romania"),
    Country("643", "RU", "러시아", "Russia"), Country("688", "RS", "세르비아", "Serbia"),
    Country("702", "SG", "싱가포르", "Singapore"), Country("703", "SK", "슬로바키아", "Slovakia"),
    Country("704", "VN", "베트남", "Vietnam"), Country("705", "SI", "슬로베니아", "Slovenia"),
    Country("710", "ZA", "남아프리카공화국", "South Africa"), Country("716", "ZW", "짐바브웨", "Zimbabwe"),
    Country("724", "ES", "스페인", "Spain"), Country("752", "SE", "스웨덴", "Sweden"),
    Country("756", "CH", "스위스", "Switzerland"), Country("764", "TH", "태국", "Thailand"),
    Country("780", "TT", "트리니다드 토바고", "Trinidad and Tobago"), Country("792", "TR", "튀르키예", "Türkiye"),
    Country("804", "UA", "우크라이나", "Ukraine"), Country("807", "MK", "북마케도니아", "North Macedonia"),
    Country("818", "EG", "이집트", "Egypt"), Country("826", "GB", "영국", "United Kingdom"),
    Country("840", "US", "미국", "United States"), Country("850", "VI", "미국령 버진아일랜드", "U.S. Virgin Islands"),
    Country("858", "UY", "우루과이", "Uruguay"), Country("860", "UZ", "우즈베키스탄", "Uzbekistan"),
    Country("862", "VE", "베네수엘라", "Venezuela"),
)}

# 국가명은 같지만 표기가 다른 값
_ALIASES = {"스코틀랜드": "826", "잉글랜드": "826", "웨일스": "826", "북아일랜드": "826"}

_BY_RAW: dict[str, str] = {}
for _c in COUNTRIES.values():
    _BY_RAW[_c.name_ko] = _c.iso
    _BY_RAW[_c.code] = _c.iso
_BY_RAW.update(_ALIASES)


def iso_for(raw: Optional[str]) -> Optional[str]:
    """상품 country 값 → ISO 숫자 코드. 모르는 값이면 None."""
    if not raw:
        return None
    value = raw.strip()
    return _BY_RAW.get(value) or _BY_RAW.get(value.upper())


def raw_values_by_iso(raw_values) -> dict[str, list[str]]:
    """DB에 있는 country 값들을 ISO 코드별로 묶는다(국가별 목록 조회의 IN 조건용)."""
    grouped: dict[str, list[str]] = defaultdict(list)
    for raw in raw_values:
        iso = iso_for(raw)
        if iso:
            grouped[iso].append(raw)
    return dict(grouped)
