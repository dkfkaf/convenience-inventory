# 화면 및 연동 계약

[요구사항 명세](../../spec.md) · [데이터 모델](../../db/data-model.md) · [검수 가이드](../../test/quickstart.md)

하나의 점포 관리자가 한국어 브라우저에서 상품·입고, 판매, 위험 경보, 폐기·변동이력과 프로모션을 관리한다. 업무일과 화면의 기록 시각은 한국 표준시 기준이다.

## 팀 결정과 화면별 소스 경로

| 결정 항목 | 현재 상태 |
| --- | --- |
| 프론트엔드 기술 스택 | Flask에서 Jinja2로 HTML을 렌더링하며, CSS로 화면을 구성한다. |
| 로컬 실행 방법 | Flask CLI의 기본 주소는 `http://127.0.0.1:5000`이다. Windows 시연 런처에 `--port 0`을 지정하면 터미널에 출력된 주소를 사용한다. [실행 방법](../../test/quickstart.md) |
| 화면 소스 경로 | Python 화면 처리는 `backend/inventory_app/web.py`, 화면별 HTML은 `backend/inventory_app/templates/`, CSS와 브라우저 보조 코드는 `backend/inventory_app/static/`에 둔다. JSON API는 `backend/inventory_app/routes.py`에 있다. |
| 브라우저 화면 주소 | `/app/products`, `/app/products/<product_id>`, `/app/sales`, `/app/risks`, `/app/waste`, `/app/movements`, `/app/promotions`, `/app/promotions/<product_id>`. 판매·폐기·이력 주소는 `product_id`, `from`, `to` 조회 조건을 받을 수 있다. |
| Flask 연동 | HTML 화면과 JSON API가 같은 조회·변경 로직을 사용한다. HTML 폼은 세션의 요청 토큰을 검증한다. JSON 변경 요청에 `Origin` 헤더가 있으면 해당 출처와 일치해야 한다. |
| 입력 및 응답 형식 | 화면의 HTML 폼은 저장 성공 시 303으로 결과 화면에 이동한다. JSON API는 `application/json`과 정수인 금액·수량·ID를 받는다. 오류는 `error.code`, `error.message`와 해당하는 경우 `error.field`를 제공한다. |

로트 등록·판매·폐기를 폼에서 재시도하면 같은 입력에 기존 요청 키를 사용한다. 성공 후 다음 제출에는 새 키를 발급한다. 판매·폐기 저장 후 해당 상품의 기록을 다시 조회한다.

상품·재고 화면에서 `q`로 상품명을 검색하고 `stock`을 `available` 또는 `expired`로 지정해 재고 상태를 좁힌다. 상품을 선택한 상태에서 로트 등록·판매·폐기 폼을 열 수 있다. 저장 후 같은 상품 상세에서 잔량과 처리된 로트 또는 변동이력을 확인한다. 모바일 목록과 상세 사이를 이동할 때 검색과 재고 필터를 유지한다.

## 조회 화면과 JSON API

| 경로 | 입력과 사용 목적 | 화면에 보여줄 결과 |
| --- | --- | --- |
| 시작 화면 | `/`에서 `/app/products`로 이동 | 상품·재고 목록과 여섯 화면 메뉴를 제공한다. |
| `GET /products` | 상품 목록 | 이름·판매가·기본 매입원가, 상품별 보유·판매 가능·기한 경과 수량, 상품 등록 폼을 표시한다. |
| `GET /products/<product_id>` | 상품 상세 | 로트 ID·잔량·소비기한·적용 원가, 상품 정보 수정과 로트 등록 폼을 표시한다. |
| `GET /sales` | `product_id`, `from`, `to`로 판매기록을 조회 | 판매일·상품·판매수량·연결 로트별 차감과 새 판매 폼을 표시한다. |
| `GET /sales/day-confirmations` | 오늘을 제외한 직전 7일의 점포 판매 기록을 조회 | 확인 여부를 설정·취소한다. 확인일의 판매 0개, 미확인·기록 있음, 미확인·자료 미상을 구분한다. |
| `GET /risks` | 선택 필터 `kind`에 `expiring`, `expired`, `disposal_risk` 또는 `unsold` | 소비기한 임박·경과, 폐기 위험, 장기 미판매를 표시한다. 상품별 근거에 기준일, 확인일 수, 일평균 판매량, 예상 판매·미판매 수량, 예상 폐기 원가를 보여준다. 예측·판정 보류에는 사유를 표시한다. |
| `GET /promotions` | 위험 상품에서 후보 조회 | 가장 가까운 위험 소비기한 우선, 이후 장기 미판매 단독 후보 순. 상품을 한 번 표시하고 적용되는 위험 사유를 모두 표시한다. |
| `GET /promotions/<product_id>` | 상품별 비교 근거 | 기준 판매가·매입원가, 판매 가능 수량, 3개 판매 방식의 구성당 매출·원가·이익·개당 이익, 구성 가능 여부와 경고를 표시한다. 후보에는 우선 검토 안 또는 검토 유보를 표시한다. 목록을 연 뒤 자정이나 재고 변동으로 후보 자격이 바뀌면 현재 상태를 표시한다. |
| `GET /waste` | `product_id`, `from`, `to`로 폐기일 기준 조회 | 전체 손실액·폐기 수량·기록 건수, 로트별 폐기일·사유·수량·적용 원가, 상품별 손실액과 비중을 표시한다. 폐기 등록은 별도 폼에서 한다. |
| `GET /movements` | `product_id`, `from`, `to`로 원인의 업무일 기준 조회 | 로트·업무일·기록 시각·변동 유형·부호 있는 수량·원인 기록을 표시한다. |

기간 필터는 ISO 날짜이며 양끝을 포함한다. 상품·기간 필터는 선택 항목이며, 비어 있으면 해당 조건으로 제한하지 않는다. 오류가 있는 날짜나 시작일이 종료일보다 늦은 입력은 화면에서 수정할 수 있게 안내한다. 조회 건수가 0이면 빈 결과임을 표시하고 합계는 0으로 표시한다.

모바일 폐기 기록은 상품·로트 아래에 폐기일과 사유를 표시하고, 실제 손실액 아래에 적용 원가를 표시한다. 변동이력 링크로 이동해도 상품·기간 조회 조건을 유지한다.

## 변경 요청

상품 상세 화면 폼은 `/app/products/<product_id>?action=lot`, `action=sale`, `action=waste`로 제출한다. 개별 업무 화면에는 `/app/products/new`, `/app/products/<product_id>/edit`, `/app/products/<product_id>/lots/new`, `/app/sales`, `/app/sales/confirm`, `/app/waste/new`가 있다. 아래 표는 같은 업무의 JSON API 경로와 필드다. HTML 판매 확인 폼은 `confirmed` 값으로 `yes` 또는 `no`를 보낸다.

| 경로 | 주요 필드 | 처리 결과 |
| --- | --- | --- |
| `POST /products` | `name`, `sale_price_won`, `purchase_cost_won` | 상품을 만들고 상세 화면으로 이동한다. |
| `POST /products/<product_id>` | `name`, `sale_price_won`, `purchase_cost_won` | 상품 정보를 수정하고 상세 화면으로 이동한다. |
| `POST /products/<product_id>/lots` | `quantity`, `expiry_kind`(`dated` 또는 `none`), `expires_on`, 선택 `unit_cost_won`, `request_key` | 로트와 등록 이력을 기록하고 상세로 돌아간다. 날짜 있음에는 유효한 날짜가 필요하고, 기한 없음에는 날짜 입력이 비어 있어야 한다. |
| `POST /sales` | `product_id`, `quantity`, `request_key` | 판매 업무일을 기록하고 로트별 차감을 반영한다. 판매 목록에서 처리된 판매와 이력을 확인할 수 있다. |
| `POST /sales/day-confirmations` | `sales_on`, `confirmed`(`true` 또는 `false`) | 지난 날짜의 판매기록에 확인 또는 확인 취소를 적용한다. |
| `POST /waste` | `lot_id`, `disposed_on`, `quantity`, `reason`, `request_key` | 로트 감소·폐기·이력을 반영한다. 폐기 목록에서 처리된 폐기와 실제 손실을 확인한다. |

`request_key`는 개별 재고 변경 작업을 식별하는 UUID다. 같은 작업을 재전송할 때는 같은 키를 유지하고, 새 작업에는 새 키를 발급한다.

| 상태 | 사용자가 보는 동작 |
| --- | --- |
| 조회 성공 | 요청한 화면 값을 표시한다. |
| 저장 성공 또는 같은 키·입력 재전송 | 완료된 기록과 갱신된 결과를 보여준다. 같은 작업의 재전송은 기존 결과를 사용한다. |
| `422` | 잘못된 입력과 관련 필드를 표시하고 정상 입력값을 유지한다. |
| `403` / `404` | 변경 요청 보호 검증에 실패하면 다시 시도할 방법을 안내한다. 존재하지 않는 상품·로트에는 찾을 수 없음 상태와 목록 링크를 표시한다. |
| `409` | 판매 가능 재고 부족·폐기 잔량 초과 또는 변경된 입력의 요청 키 재사용을 설명한다. 수량과 기록은 반영되지 않는다. |
| `503` | 다른 작업이 처리 중이라면 잠시 뒤 같은 폼을 재시도할 수 있도록 안내한다. |

재고·판매·폐기 수량은 개 단위 정수로 표시한다. 예측값과 개당 이익은 소수 둘째 자리까지 반올림한 문자열로 반환한다. 경고와 검토 후보의 판정은 원래 계산값을 사용한다.
