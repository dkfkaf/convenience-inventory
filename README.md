# 편의점 재고 손실 예측 및 프로모션 의사결정 지원

단일 편의점의 상품·입고·판매·폐기를 관리하는 Team 4 프로젝트입니다. 소비기한과 최근 7일의 판매기록으로 재고 위험을 확인하고, 정상 판매·1+1·2+1의 수익성을 비교할 수 있습니다.

## 주요 기능

| 화면 | 기능 |
| --- | --- |
| 상품·재고 | 상품과 소비기한별 로트를 등록하고 보유·판매 가능·기한 경과 수량을 조회합니다. |
| 판매 | 소비기한이 가까운 로트부터 차감하고 판매기록과 로트별 차감을 남깁니다. 직전 7일의 기록을 확인할 수 있습니다. |
| 위험 경보 | 소비기한 임박·경과, 예상 폐기 위험, 장기 미판매와 판단 보류 사유를 보여줍니다. |
| 폐기·재고변동이력 | 실제 폐기를 등록하고 상품·기간별 폐기량과 손실을 조회합니다. 손실은 폐기 당시 기록한 로트 원가를 기준으로 계산합니다. |
| 프로모션 | 위험 상품의 정상 판매·1+1·2+1 이익과 구성 가능 수량을 비교합니다. |

Flask·Jinja2·CSS로 화면을 제공하고 MySQL 8.4 LTS에 재고와 이력을 저장합니다. CI는 Python 3.12, pytest, Chromium을 사용합니다. 상세 범위는 [요구사항 명세](spec.md)를 참고하세요.

## Windows에서 시연

Python 3.12와 MySQL 8.4를 준비한 뒤 저장소 루트의 PowerShell에서 실행합니다.

```powershell
python -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r backend/requirements.txt
& $python test/start_local_demo.py --port 0
```

런처가 임시 MySQL과 시연 데이터를 준비합니다. 폐기 화면의 HTTP 응답을 확인한 뒤 기본 브라우저를 엽니다. 접속 주소는 터미널에 표시되고 포트는 실행마다 달라질 수 있습니다. 시연 중에는 터미널을 열어 두고 종료할 때 Ctrl+C를 누릅니다. 기존 MySQL 스키마로 실행하거나 테스트하려면 [실행·검수 가이드](test/quickstart.md)를 참고하세요.

## 테스트

[실행·검수 가이드](test/quickstart.md)에서 테스트 전용 MySQL 스키마와 Chromium을 준비한 뒤 실행합니다.

```powershell
& $python -m pytest -v test
& $python -m pytest -v test/browser_flows.py
```

`main` 대상 PR에서 DB 스키마, 백엔드·DB 통합, Chromium 검사를 실행합니다. 재현 시나리오와 실행 결과는 [검수 기록](tasks.md)에 있습니다.

## 문서와 소스

| 문서 | 내용 |
| --- | --- |
| [요구사항 명세](spec.md) · [요구사항 점검표](test/checklists/requirements.md) | 기능 범위, 시나리오, 성공 기준 |
| [구현 계획과 팀 WBS](plan.md) · [작업 목록](tasks.md) | 구현 순서, 역할별 일정, 최종 검수 |
| [ERD와 데이터 모델](db/data-model.md) · [설계 결정](backend/research.md) | 스키마, 트랜잭션, 수요 배정과 이익 계산 |
| [화면·API 계약](front-end/contracts/ui.md) | 화면 경로, 폼과 API의 입력·응답 |
| [실행·검수 가이드](test/quickstart.md) | DB 설정, 시연 순서, pytest와 Chromium 실행 |
| [초기 설계 PDF](output/pdf/) | 2026-11-20 생성한 요구사항·ERD·논리 설계·통합 보고서 |

화면과 API는 `backend/inventory_app/`, 초기화 SQL은 `db/schema.sql`, 자동 테스트는 `test/`에 있습니다.
