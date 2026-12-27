# Toss Open API 1.2.32 / AsyncAPI 1.2.3 활용 개선 로드맵

- **작성일**: 2026-12-27
- **기준 리비전**: `ee8ce9f` (OpenAPI 1.2.32 / AsyncAPI 1.2.3 반영), `84ce0f4` (`infrastructure.toss.rest` 패키지 리팩터링)
- **참조 스펙**:
  - `docs/reference/toss-openapi.json` (REST OpenAPI 3.1.0, v1.2.32)
  - `docs/reference/toss-asyncapi.json` (WebSocket AsyncAPI 3.0.0, v1.2.3)
  - `docs/architecture.md` (레이어드 아키텍처 의존 규칙)

---

## 1. 현재 프로젝트 기준선 (Context Handoff)

이 프로젝트는 **KIS + 토스증권 멀티 브로커 기반 규칙형 자동매매(RAOEO, Value Averaging, Rebalancing) + 통합 포트폴리오/일일 리포트 + 실시간 웹/텔레그램 모니터링** 시스템이다.

현재 토스 연동 구조는 다음과 같다:

- **루트 (`src/infrastructure/toss/`)**:
  - `auth.py`: OAuth2 Client Credentials 토큰 발급/파일 캐시/만료 갱신
  - `client.py`: `request_json()`, `get_result()`, `post_json_result()` (HTTP 429 재시도, HTTP 401 `expired-token`/`token-revoked` 1회 자동 토큰 재발급 재시도, 민감정보 마스킹 로깅, 실패 알림 훅)
  - `rate_limit.py`: 그룹별 토큰 버킷 (1.2.32 최신 그룹·기본 TPS 반영, 전역 `min_request_interval = 0.0` 기본값 + `ORDER_INFO` 09:00~09:10 KST 3 TPS 피크 상한)
  - `account_cache.py`: `accountSeq` 프로세스 캐시
  - `broker.py`, `portfolio.py`: 앱용 브로커/포트폴리오 파사드
- **REST 래퍼 (`src/infrastructure/toss/rest/`)**:
  - `account.py`: `get_accounts`, `get_holdings`, `get_transactions`
  - `market_data.py`: `get_prices`, `get_orderbook`, `get_trades`, `get_price_limit`, `get_candles`
  - `market_info.py`: `get_exchange_rate`, `get_kr_market_calendar`, `get_us_market_calendar`, `get_market_indicator_*`
  - `stocks.py`: `list_stocks`, `get_stock_*`, `get_rankings`, `get_investor_trading_rankings`, `get_sectors`, `get_sector_*`
  - `orders.py`: `create_order`, `modify_order`, `cancel_order`, `get_order`, `get_orders`, `get_buying_power`, `get_sellable_quantity`, `get_commissions`, `*_conditional_order*`
- **WebSocket (`src/infrastructure/toss/ws/`)**: `client.py`(TLS 연결, 60초 `PING`, full-replace 구독, 선제/401/`auth-revoked` 토큰 갱신 재연결, 재연결 시 미체결 재동기화), `event_handler.py`(주문 전용 LOSSLESS 워커 + 시세 전용 병합 워커 분리), `quote_tracker.py`(`trade:us`/`trade:kr` 실시간 체결가 + 일봉 전일대비·일중 저~고 + `portfolio.json` 내 수익률 + 초기 스냅샷 워밍업) — 1·2단계 연동 완료 (`TOSS_ENABLE_WS` / `KIS_ENABLE_MARKET_WS`로 제어 가능)

### 새 컨텍스트에서 반드시 지킬 아키텍처 제약

- 의존 방향: `interfaces -> application -> domain / application.ports <- infrastructure`, 조합 루트는 `src/main.py`와 `src/runtime_wiring.py`.
- `infrastructure`는 `interfaces`를 직접 import할 수 없다 (`tests/architecture/test_boundaries.py`로 강제됨). 알림·브로드캐스트는 composition root에서 콜백으로 주입한다.
- 호환용 forwarding shim 모듈은 만들지 않는다.
- 런타임 실행은 Docker 전용이며, 호스트 검증은 `venv/bin/ruff check src tests`, `venv/bin/mypy`, `venv/bin/pytest tests`를 사용한다.

---

## 2. 우선순위별 신규 기능 활용 과제

### P1 (최우선). 토스 실시간 WebSocket 런타임 연동 (`wss://openapi-ws.tossinvest.com/ws/v1`)

#### 왜 이 프로젝트에 가장 도움이 되는가
현재 KIS는 WebSocket(`src/infrastructure/kis/ws_manager.py`, `event_handler.py`)을 통해 체결 알림, 미체결 자동 동기화, `market_state` 실시간 가격 갱신, 웹 대시보드 이벤트 스트리밍을 제공하지만, **토스는 REST 폴링만 사용**한다. 토스 WebSocket을 도입하면 두 브로커의 운영 UX가 동등해지고 REST 의존도와 지연이 크게 줄어든다.

#### 활용할 AsyncAPI 채널
1. **`personal:order` (LOSSLESS, 최우선)**
   - 구독 대상: `accountSeq` (예: `{"type": "personal:order", "codes": ["1"]}`)
   - 효과:
     - 토스 계좌로 제출한 RAOEO/VA/리밸런싱 주문의 접수·부분체결·전량체결·취소·거부 이벤트를 즉시 텔레그램 알림으로 전송
     - 주문 상태 변경 시 `infrastructure.order_admin.sync_open_orders()`를 자동 트리거해 웹 대시보드 미체결 목록을 실시간 동기화
     - 토스 앱에서 수동으로 낸 주문 변화도 대시보드에 즉시 반영
2. **`trade:us` / `trade:kr` (LOSSY, 2단계)**
   - 구독 대상: 보유/전략 타깃 종목 심볼
   - 효과:
     - `state.market_state`에 실시간 체결가를 공급해 5분 주기 리밸런싱(`src/interfaces/scheduler/order_runner.py`) 및 전략 계산 시 REST 현재가 조회를 축소
     - KIS 해외시세 WebSocket 장애 시 이중화 가격 소스로 활용
3. **`personal:conditional-order` (LOSSLESS, 선택)**
   - 조건주문 기능을 실제 전략/운영에 연결할 때 상태 추적용으로 동일 연결에서 추가 구독

#### 구현 시 반드시 지켜야 할 스펙 제약 (`docs/reference/toss-asyncapi.json`)
- **인증**: Handshake 헤더에 `Authorization: Bearer {access_token}` (REST와 동일 토큰, 허용 IP 정책 동일)
- **구독 모델**: **선언형 full-replace** — JSON 배열 1개를 보낼 때마다 기존 구독 전체를 대체 (빈 배열 `[]` = 전체 해제). `subscriptions.rejected[]`로 거부된 항목은 재선언 목록에서 제거해야 무한 반복 거부를 막을 수 있음
- **Keepalive**: 서버가 클라이언트 수신 **180초 무응답 시 연결 종료** (서버 푸시는 타이머를 리셋하지 않음) → **60초 간격 텍스트 프레임 `PING`** 송신 필수 (`{"type": "pong"}` 응답)
- **한도**: 계정당 동시 연결 **최대 2개**, 연결당 구독 **100건** (`codes` 합산), 선언 빈도 **5회/초**
- **장애·재연결 복구**:
  - `auth-revoked` 수신 시 토큰 재발급 후 재연결 (`expires_at` 전 선제 재발급 + 재연결 권장)
  - `server-shutdown` 또는 네트워크 단절 재연결 직후 **끊긴 구간 이벤트는 재전송되지 않으므로 `GET /api/v1/orders` (`OPEN`/`CLOSED`)로 상태 재동기화** 필수
  - `personal:order`는 LOSSLESS이지만 클라이언트 수신이 2초 이상 막히면 서버가 연결을 종료하므로, 수신 루프에서 무거운 REST 동기화/텔레그램 전송은 별도 워커 스레드/큐로 비동기 위임

#### 권장 배치
- `src/infrastructure/toss/ws/client.py`: 연결, `PING` 루프, full-replace 구독 관리, 재연결 백오프
- `src/infrastructure/toss/ws/event_handler.py`: `personal:order` / `trade:*` 프레임 파싱, 중복 제거, 주입된 콜백(텔레그램 알림, `sync_open_orders`, `market_state`/대시보드 브로드캐스트) 호출
- `src/main.py` / `src/runtime_wiring.py`: `/system_on` 시 시작, `/system_off` 시 정상 종료

---

### P2 (높은 실용성). 거래내역 조회(`GET /api/v1/transactions`) 기반 현금흐름·배당·체결 검증

#### 왜 이 프로젝트에 도움이 되는가
`src/infrastructure/toss/rest/account.py`의 `get_transactions()`는 매매(`BUY`/`SELL`), 배당(`DIVIDEND`), 이자(`INTEREST`), 환전(`EXCHANGE_IN`/`EXCHANGE_OUT`), 입출금(`DEPOSIT`/`WITHDRAWAL`), 수수료(`FEE`), 증권 입출고를 KR/US 통합 커서 페이징으로 제공한다.

#### 구체적 적용 아이디어
1. **일일/주간/월간 텔레그램 리포트 확장**
   - 현재 일일 포트폴리오 리포트(`src/interfaces/scheduler/portfolio_runner.py`, `src/interfaces/telegram/portfolio_formatter.py`)는 시점 스냅샷(평가액·수익률) 중심이다.
   - `DIVIDEND`, `INTEREST`, `FEE` 거래내역을 집계해 최근 배당금·이자·실제 매매 수수료/세금(`commission`, `tax`, `netAmount`) 요약을 리포트에 추가할 수 있다.
2. **전략 실행 이력(`strategy_history.json`) ↔ 실제 체결/결제 대조**
   - `BUY`/`SELL` 내역의 `filledPrice`, `quantity`, `settled`와 `strategy_history.json`을 비교해 체결 누락·부분체결·슬리피지를 사후 점검하는 진단 기능 추가 가능.
3. **Google Sheets 수기 입력 축소**
   - 토스 계좌의 배당·환전·입출금을 시트에 수동 관리 중이라면 API 조회로 대체 가능.

#### 구현 시 주의사항 (`docs/reference/toss-openapi.json`)
- `from`/`to`는 주문일·체결일이 아니라 **결제일(`settlementDate`, KST)** 기준이다 (예: 9/29 매수 → 10/1 결제면 `to=2026-09-30`에 미포함).
- `isCancellation=true`인 취소 거래는 **원거래 없이 취소 거래만** 내려오며 `transactionType`은 원거래 유형을 유지한다. 단순 합산 시 부호 반전 또는 별도 처리가 필요하다.
- 미결제 내역이 먼저, 결제 완료 내역이 뒤에 정렬되며, 반환 건수가 `limit`보다 적어도 `hasNext`가 `true`일 수 있으므로 반드시 `hasNext`와 `nextCursor`로 끝까지 순회한다.

---

### P3 (운영 안정성 보강). 장 캘린더·사전 주문 가드·기존 토스 클라이언트 개선 ✅ (1~3 완료, 4 향후 확장용)

신규/개선 API와 함께 아래 항목을 처리하면 자동매매 안정성과 응답 속도가 실질적으로 개선된다.

1. **[완료] 미국/국내 장 캘린더 실전 연동 (`rest/market_info.py`)**
   - `src/infrastructure/market_signals.py`의 `get_us_rebalancing_window()`가 `get_us_market_calendar()`를 일 1회 캐시해 휴장일 및 **미국 반장(Early Close, 13:00 ET 마감 → 09:40~12:40 ET)** 을 반영하고, `src/interfaces/scheduler/order_runner.py`가 주말 제외 및 동적 실행 시간대를 적용하도록 연동 완료 (`src/runtime_wiring.py` 주입).
2. **[완료] 매수 유의사항 사전 가드 (`GET /api/v1/stocks/{symbol}/warnings`)**
   - `src/infrastructure/toss/rest/stocks.py`에 `get_stock_warnings()` 래퍼 추가 완료 (미구현 REST 엔드포인트는 `GET /api/v1/stocks` 1개만 남음).
   - `src/infrastructure/toss/broker.py`에 `TOSS_ENABLE_BUY_WARNING_GUARD` 옵션 가드 추가 완료 (활성화 시 `BUY` 주문 전 정리매매·단기과열·투자경고/위험·VI 발동 종목 차단, 조회 실패 시 fail-closed).
3. **[완료] 기존 토스 인프라 개선점**
   - **[완료] 전역 1초 슬립 완화 (`src/infrastructure/toss/rate_limit.py`)**: 기본 `min_request_interval = 0.0` 전환, 대소문자 무관 서버 헤더(`X-RateLimit-Limit`/`Remaining`/`Reset`) 반영 및 reset 대기 버그 수정, `ORDER_INFO` 피크(09:00~09:10 KST) 3 TPS 상한 적용.
   - **[완료] `401 token-revoked` / `expired-token` 1회 자동 재발급 재시도 (`src/infrastructure/toss/client.py`, `auth.py`, `src/main.py`)**: 프로세스 락 기반 `refresh_access_token()`(동시 401 재사용) 및 `configure_token_refresher()` 1회 재시도 연동 완료.
   - **[완료] 토스 미체결 조회 페이징 및 주문 정정 지원 (`src/infrastructure/order_admin.py`, `src/interfaces/telegram/portfolio_formatter.py`)**: `_fetch_toss_open_orders()` `hasNext`/`nextCursor` 순회, KR(수량 필수)/US(수량 미전달) 분기 기반 `modify_order()` 정정 연동, `OPG`/`MOC` 라벨 분기 완료.
   - **[완료] 영숫자 KRX 종목코드(`0101N0` 등) 통화/시장 판별 정리**: `src/domain/portfolio/symbols.py`(`is_krx_symbol`, `is_kr_asset`) 도입 후 `portfolio_runner.py`, `portfolio_formatter.py`, `web/server.py`, `kis/event_handler.py`, `order_admin.py`, `stocks.py`에 메타데이터 우선 + 영숫자 KRX 코드 지원 적용 완료.
4. **[보류 / 향후 확장용] 조건주문 (`rest/orders.py`) + `personal:conditional-order`**
   - 현재 RAOEO/VA/리밸런싱은 스케줄 기반 일반 지정가/LOC 주문으로 충분하지만, 향후 손절/익절(OCO)이나 예약 진입+청산(OTO) 전략을 도입할 때 토스 서버 측 감시로 위임할 수 있다 (`expireDate` 최대 1년, 수정/취소 시 `409` 동시처리 충돌 처리 필요).

---

### P4 (보류 / 향후 확장용). 섹터 5종 및 투자자별 순매수·순매도 랭킹

- 대상: `src/infrastructure/toss/rest/stocks.py`의 `get_sectors`, `get_sector_*`, `get_investor_trading_rankings`
- 판단: 현재 프로젝트의 핵심 목적인 **고정 타깃 기반 규칙형 전략(RAOEO/VA/Rebalancing) 및 보유 자산 관리**에는 직접 필요하지 않다.
- 활용 시점:
  - 텔레그램 아침 시장 브리핑(주도 섹터 + 외인/기관 순매수 상위 요약)을 추가할 때
  - 섹터 로테이션·모멘텀 기반 신규 전략을 도입할 때 (래퍼는 이미 준비되어 있으므로 애플리케이션/도메인 로직만 추가하면 됨)

---

## 3. 새 컨텍스트 시작용 권장 작업 단위

다른 대화에서 이 문서를 참조해 작업을 시작할 때는 한 번에 모두 구현하지 말고 아래 단위로 쪼개 진행하는 것을 권장한다.

1. [x] **트랙 A (실시간성 — 1단계 `personal:order` + 2단계 `trade:us`/`trade:kr`)** ✅ 완료: `src/infrastructure/toss/ws/` (`client.py`, `event_handler.py`, `quote_tracker.py`) 구현, 주문 알림·미체결 동기화, 시세창 토스 이관(심플 계좌형: 현재가·전일대비·일중 저~고·내 수익률), KIS WS 주문통보 전용 전환, 웹 Quotes 행 단위 제자리 DOM 갱신 및 `/api/quotes` 초기 스냅샷 연동
2. [ ] **트랙 B (리포트/정산)**: `get_transactions()` 기반 토스 배당·이자·수수료·체결 요약 서비스 및 텔레그램 명령/일일 리포트 확장
3. [x] **트랙 C (안정성/성능)** ✅ 완료: `rate_limit.py` 전역 간격 개선 + `client.py` `401` 토큰 자동 재발급 + `order_admin.py` 토스 미체결 페이징/정정/`OPG` + `get_us_market_calendar()` 리밸런싱 시간대 연동 + `get_stock_warnings()` 매수 유의사항 가드 + 영숫자 KRX 종목코드 판별 정리
