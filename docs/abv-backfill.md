# 도수(ABV) 누락값 검증 후 보강

프론트 요청사항 #13. 일부 원본 CSV에 도수가 비어 있어 `products.abv`가 NULL로 저장된다. 임의 추정이나 비슷한 상품명으로 자동 병합하지 않는다.

## 적용 대상
- `data/abv/verified_abv_v1.json`: 정확한 **상품 ID·현재 상품명**과 제조사 등 확인 가능한 HTTPS 출처를 적은 보수적 교정 목록
- 1차 항목 `whisky_wp_0029` / `Ardbeg 10` / **46%** — 공식 상품 페이지: https://www.ardbeg.com/en-int/products/ardbeg-ten-years-old
- 다른 증류소 제품·배치·수출 시장은 ABV가 다를 수 있으므로 일괄 추정 금지. 라벨/제조사 확인 후 목록에 추가

## 실행
아래 명령은 현재 `DATABASE_URL`이 가리키는 DB를 사용한다. **운영 RDS 변경은 별도 승인·백업 후 진행.**

```bash
python -m bottleuniverse.products.backfill_abv --input data/abv/verified_abv_v1.json
# 'validated' 결과를 확인한 다음, 운영 DB 백업과 승인 후에만:
python -m bottleuniverse.products.backfill_abv --input data/abv/verified_abv_v1.json --apply
```

기본은 **읽기 전용**이다. 모든 대상이 존재하고 활성화되었으며 정확한 이름이고, 기존 ABV가 NULL일 때만 전체 트랜잭션으로 기록한다. 하나라도 다르면 전체를 거절한다. 기존 비NULL ABV는 덮어쓰지 않는다. `abv_estimated`는 건드리지 않으며 공식 출처 자료를 사용한다.

검증하려면 `GET /v1/products/whisky_wp_0029` 및 `/v1/dogam/countries/826/products?q=Ardbeg%2010`을 조회한다. 나머지 누락 항목은 ID·병입 시장·원본 라벨 대조 후 별도 교정 파일에 추가.
