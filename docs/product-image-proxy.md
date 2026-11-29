# 상품 이미지 프록시 (선택 기능)

프론트 요청사항 #10. 일부 `image_url` 원본 이미지는 외부 사이트가 브라우저 Referer를 보고 403을 반환한다. 기존 `image_url`은 호환성을 위해 유지하고, 선택적으로 백엔드 경유 이미지 링크 `image_proxy_url`을 제공한다.

## 제한 및 안전
- 기본값 **비활성**. `PRODUCT_IMAGE_PROXY_ENABLED=1`로 운영자가 명시적으로 활성화해야 한다.
- 현재 허용된 호스트는 **www.connosr.com** 하나, `https://` + `/image/...` JPG/PNG/WebP 파일 경로만 허용한다. DB에 저장된 상품 URL만 조회할 수 있고 API 사용자가 외부 URL을 넣을 수 없다.
- 이미지 전송 시 서버가 원본으로 요청하므로 원본 출처의 403 정책이 바뀔 수 있다. 성공을 보장하지 않는다.
- 리다이렉트 금지, 응답 미디어 타입 검사, 최대 2 MiB, 짧은 타임아웃, 공개 활성 상품만 응답한다.
- 상류 제공자의 재배포·프록시 이용약관과 저작권/라이선스를 **확인한 뒤** 활성화한다. CDN/캐시, 호출량 제한 및 비용 모니터링이 필요하다.
- upstream 에러/비활성/차단/과도한 이미지 크기 등은 404 처리하여 앱에서 placeholder를 표시할 수 있다.

## API
- `GET /v1/products/{id}` 응답에 `image_proxy_url`(상대 경로 또는 null) 추가.
- 도감 `GET /v1/dogam/countries/{iso}/products`와 내 보관함 `GET /v1/users/me/products`의 각 `product`에도 동일한 필드 추가.
- 프록시 활성화 시 `GET /v1/products/{id}/image`에서 이미지 바이트 반환.
- 프론트는 `image_proxy_url`이 있으면 **API_BASE_URL + image_proxy_url**을 이미지 소스로, 없으면 기존 `image_url` 또는 placeholder를 사용할 수 있다. `image_proxy_url`은 이미 상대 경로이므로 현재 API의 `/v1` 중복 연결에 주의.
- `httpx`로 서버가 이미지를 가져오며, 서버에서 실제 소스 이미지 접근 가능 여부는 운영 환경에서 검증해야 한다.

## 운영 활성화 (권리·약관 확인 후)
EC2의 기존 비밀 `.env`에 `PRODUCT_IMAGE_PROXY_ENABLED=1`을 추가하고 `docker compose -f docker-compose.prod.yml up -d --no-deps --force-recreate app`으로 재생성한다. 배포 파이프라인을 통해 컨테이너가 바뀌어도 `.env` 설정은 유지된다. **승인 전에는 설정을 변경하지 않는다.**
