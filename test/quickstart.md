# 시연 및 검수 가이드

[구현 계획](../plan.md) · [화면 계약](../front-end/contracts/ui.md) · [명세의 검수 시나리오](../spec.md#사용자-시나리오-및-검수)

아래 명령은 저장소 루트에서 실행한다. Python 3.12, MySQL 8.4 LTS, Windows PowerShell 5.1 이상과 브라우저를 준비한다.

## Windows에서 임시 DB로 바로 시연

```powershell
python -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r backend/requirements.txt
& $python test/start_local_demo.py --port 0
```

런처는 `PATH` 또는 Windows의 기본 설치 경로에서 `mysqld.exe`를 찾아 임시 MySQL을 시작한다. 시연 기준일은 `2026-11-18`이며, 폐기 세 건과 손실 합계 6,600원을 제공한다. 폐기 화면이 HTTP 200을 반환하면 기본 브라우저가 열린다. 자동으로 열린 탭을 놓쳤다면 같은 PC의 브라우저에서 **현재 터미널에 출력된 주소**를 사용한다. `--port 0`의 포트는 실행마다 달라질 수 있다.

시연 중에는 터미널을 열어 둔다. Ctrl+C로 정상 종료하면 임시 DB를 정리한다. 브라우저를 열기 전에 화면과 폐기 합계만 확인하려면 `& $python test/start_local_demo.py --port 0 --check`를 실행한다.

## 별도 MySQL 검수 스키마로 실행

로컬 또는 팀 검수용 MySQL에서 `convenience_inventory_demo`와 `convenience_inventory_test`라는 별도 빈 스키마를 `utf8mb4`로 준비한다. 두 스키마에 필요한 권한을 받은 개발용 계정을 사용한다. `init-db`는 현재 시연 스키마의 테이블을 준비하고 기존 데이터는 보존한다. `seed-demo`는 비어 있는 시연 스키마에 가상 데이터를 입력한다. 시연을 처음부터 반복하려면 새 시연 스키마를 준비하고 연결값을 바꾼다.

```powershell
python --version
python -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r backend/requirements.txt -r test/requirements-dev.txt

$env:INVENTORY_DB_HOST = '127.0.0.1'
$env:INVENTORY_DB_PORT = '3306'
$env:INVENTORY_DB_USER = Read-Host 'MySQL 검수용 사용자'
$inventoryDbPassword = Read-Host 'MySQL 검수용 비밀번호' -AsSecureString
$env:INVENTORY_DB_PASSWORD = [Net.NetworkCredential]::new('', $inventoryDbPassword).Password
$env:INVENTORY_DB_NAME = 'convenience_inventory_demo'
$env:INVENTORY_TEST_DB_NAME = 'convenience_inventory_test'
$env:INVENTORY_DEMO_DATE = '2026-11-18'

& $python -m flask --app backend.inventory_app init-db
& $python -m flask --app backend.inventory_app seed-demo
& $python -m pytest -v test
& $python -m flask --app backend.inventory_app run --host 127.0.0.1
```

브라우저에서 `http://127.0.0.1:5000`을 열면 Flask가 상품·재고 화면을 제공한다. 화면은 `backend/inventory_app/templates/`의 Jinja2 템플릿과 `backend/inventory_app/static/`의 정적 파일을 사용한다.

자동 검수는 `INVENTORY_TEST_DB_NAME`으로 설정한 테스트 스키마만 사용한다. 동시 차감 검수는 같은 테스트 스키마에 MySQL 연결 두 개를 열어 진행한다. `INVENTORY_DEMO_DATE`는 가상 데이터의 기준일이며 실제 점포 날짜로 동작할 때는 비운다.

## 기존 MySQL 스키마에 DB 보완 적용

새 스키마에는 `init-db`가 판매일 인덱스와 폐기 복합 외래 키를 적용한다. 기존 스키마는 위 환경 변수에 적용할 DB를 지정한 뒤 스키마 변경 권한이 있는 계정으로 아래 SQL을 실행한다. `mysql`은 MySQL 명령줄 클라이언트이며 실행 시 비밀번호를 묻는다.

```powershell
$inventoryMysqlArgs = @(
    "--host=$env:INVENTORY_DB_HOST"
    "--port=$env:INVENTORY_DB_PORT"
    "--user=$env:INVENTORY_DB_USER"
    '--password'
    "--database=$env:INVENTORY_DB_NAME"
)
mysql @inventoryMysqlArgs --execute 'source db/migrations/001_sales_index_and_waste_lot.sql'
mysql @inventoryMysqlArgs --execute 'source db/check_stock_balances.sql'
```

변경 SQL은 대응하는 폐기기록이 없거나 로트가 다른 변동이력을 먼저 조회한다. 세션의 외래 키 검사가 꺼져 있어도 새 제약을 추가할 때 기존 데이터를 검사한다. 불일치가 있으면 복합 외래 키 추가가 중단된다. 표시된 이력 ID와 실제 로트를 확인해 데이터를 정리한 뒤 같은 변경 SQL을 다시 실행한다. 이미 적용된 단계는 건너뛴다.

잔량 검증 SQL은 데이터를 읽고, 현재 잔량과 변동이력 증감 합계가 다른 로트만 반환한다. 결과가 0건이면 두 수량이 일치한다.

## 화면 시연 순서

아래 시나리오는 위의 별도 MySQL 시연 스키마에서 `seed-demo`를 실행한 상태로 시작한다. 임시 DB 런처에서는 폐기 기록이 이미 세 건 만들어져 있으므로 시나리오 7의 초기 잔량을 재현하려면 별도 시연 스키마를 사용한다.

| 시연 | 화면과 준비 | 확인할 결과 |
| --- | --- | --- |
| 1. 등록과 판매 | **상품·재고**에서 판매가 2,000원·원가 1,100원 상품과 기한이 다른 5개·8개 로트를 등록한다. 시연 데이터의 다른 상품에서 기한이 다른 2개·5개 로트를 확인하고 **판매**에서 4개를 기록한다. | 새 상품의 총 보유는 13개다. 판매 4개는 빠른 기한 로트 2개와 다음 로트 2개로 나뉘고 판매 기록에서 확인된다. |
| 2. 판매 가능 수량 초과 | 기한 경과 3개와 판매 가능 5개가 있는 상품에 6개 판매를 입력한다. | 부족 사유가 표시되고 입력한 수량은 유지된다. 상품 상세와 판매 기록을 다시 열어 수량과 기록을 확인한다. |
| 3. 위험 계산 | **위험 경보**에서 최근 확정 판매가 21개이고 오늘까지인 5개 로트와 이틀 뒤까지인 8개 로트가 있는 상품을 조회한다. | 일평균은 3개다. 예상 판매는 각각 3개·6개, 예상 미판매는 2개씩, 예상 폐기 원가는 2,200원씩이다. |
| 4. 0과 미확인 | 기한 없는 장기 미판매 상품을 확인한다. **판매**에서 직전 7일 중 한 날짜를 미확인으로 바꾸고 위험을 다시 조회한다. 기한 임박·경과도 함께 조회한 뒤 날짜를 재확인한다. | 7일이 확인되면 판매 0인 상품에 장기 미판매가 표시된다. 하루를 해제하면 예측과 해당 판정이 보류된다. 판매기록이 있는 상품은 판매가 있었음을 표시한다. 기한 알림은 날짜에 따라 계속 표시된다. |
| 5. 당일과 다음 날 | **시연 김밥 · 자정 경계**를 조회한 뒤 서버를 정지한다. 판매·폐기 처리 없이 `INVENTORY_DEMO_DATE`를 `2026-11-19`로 바꾸고 재실행한다. 검수 뒤 원래 날짜로 되돌린다. | 당일에 판매 가능 2개, 임박, 예상 미판매 0개를 표시한다. 다음 날에는 보유 2개, 기한 경과 2개, 판매 가능 0개를 표시한다. |
| 6. 비교와 구성 수량 | **프로모션**에서 판매가 2,000원·원가 1,100원 상품을 조회한다. 판매 가능 6개와 2개인 예시에서 각각 비교한다. | 개당 이익은 정상 900원, 1+1 −100원, 2+1 약 233.33원이다. 6개일 때 2+1 검토와 저수익 표시, 2개일 때 구성 재고 부족과 검토 유보가 표시된다. |
| 7. 폐기와 원가 이력 | **폐기**에서 원가 1,100원이고 잔량이 5개인 로트의 3개를 폐기한다. 상품 원가를 1,400원으로 수정하고 해당 기간 폐기와 이력을 다시 조회한다. | 잔량 2개, 폐기량 3개, 폐기 손실 3,300원과 −3개 이력 한 건이 표시된다. 기존 폐기 손실은 3,300원으로 유지된다. |

## 자동 검수 대응

브라우저 검수는 테스트용 MySQL 설정을 마친 뒤 실행한다. Chromium이 Flask에 접속해 JavaScript를 끈 상태에서 상품·로트 등록, 판매, 날짜 확인, 위험 예측, 행사 비교, 폐기·변동이력의 `SC-01~05`를 확인한다.

```powershell
& $python -m pip install 'playwright>=1.50,<2'
& $python -m playwright install chromium
& $python -m pytest -v test/browser_flows.py
```

다운로드한 Chromium을 실행할 수 없는 Windows 환경에서는 `$env:INVENTORY_BROWSER_CHANNEL = 'chrome'`을 설정한 뒤 같은 테스트 명령으로 설치된 Chrome을 사용한다.

| 검수 모듈 | 명세 시나리오 | 자동 확인 |
| --- | --- | --- |
| `test_inventory.py` | S1-1, S1-2, S1-3, S4-1, S4-2, S4-3 | 동일 키와 다른 키 재시도, 동시 판매·폐기, 이력 쓰기 오류 롤백, 로트별 증감 합계, 폐기 원가 유지 |
| `test_risk.py` | S2-1, S2-2, S2-3, S2-4, S2-5 | 오늘을 뺀 7일, 자정 전후, 임박 3·4일 경계, 기한 없는 미판매, 알려진 판매가 있는 미확인일, 최초 등록 후 7일 미만 |
| `test_promotions.py` | S3-1, S3-2, S3-3, S3-4 | 판매 방식별 구성당 이익과 개당 이익, 손익분기와 정확히 50%, 재고 부족, 후보 중복 제거·정렬 |
| `test_web.py` | S1-1, S2-2, S3-1, S4-1, S4-2 | T002에서 합의한 연동 방식에 따른 저장 결과, 중복 제출, 필터·빈 결과, 입력 오류와 충돌, 변경 요청 보호 |

검수는 [성공 기준 SC-01~SC-05](../spec.md#성공-기준)를 충족할 때 완료한다. 브라우저 시연과 같이 쓸 잔량과 원인 기록을 자동 검수에서도 대조한다.
