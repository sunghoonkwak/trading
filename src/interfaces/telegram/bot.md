# Telegram Bot (`src/interfaces/telegram/bot.py`)

텔레그램 봇의 초기화, 핸들러 등록, 실행 루프 관리를 담당하는 메인 모듈입니다.
비동기(`asyncio`) 환경에서 `python-telegram-bot`을 실행하며, 별도 스레드에서 폴링을 수행합니다.

## Core Logic (핵심 로직)

1. **자격 증명 로드**: `telegram.txt`에서 토큰과 Chat ID를 읽어옵니다.
2. **비동기 루프 생성**: 메인 스레드와 충돌하지 않도록 별도의 `asyncio` 이벤트 루프를 생성합니다.
3. **핸들러 등록**: 수신 `chat_id` 인가 가드(`group=-2`), system lifecycle(`group=-1`),
   포트폴리오, 전략, 메모, 일일 리포트(`/daily_report`, DI된 `history_dir` 사용) 등
   기능별 핸들러를 등록합니다. 설정된 `chat_id` 외의 요청은 모두 차단되며,
   Trading runtime이 OFF이면 매매/조회 명령과 콜백(`port_`, `strategy_`, `reb_`,
   `clear_strategy_history_`)은 `/system_on` 안내로 차단됩니다.
4. **폴링 시작**: `Application.start_polling()`을 호출하여 메시지를 수신합니다.
5. **초기화 메시지**: 봇이 시작되었고 trading runtime은 OFF임을 알리며
   `/system_on` 중심의 초기 안내 메시지를 전송합니다. `/system_on` 성공
   뒤에는 기존 trading 명령 안내와 `/system_off` 안내를 함께 전송합니다.

## Key Functions (주요 함수)

### `initialize_telegram`
봇 스레드를 생성하고 시작합니다. 메인 프로세스(`main.py`)에서 portfolio와
rebalancing application collaborators를 명시적으로 전달해 호출합니다.

- **출력 (Output)**: `bool` (성공 여부)
- **중복 방지 (Lock)**: `threading.Lock`과 `_is_initialized` 플래그로 중복 실행을 방지하며, 자격 증명 로드와 봇 스레드 시작이 성공한 뒤에만 초기화 완료로 표시합니다.
- **Session ID**: 봇 시작 시 무작위 UUID(8자리)를 생성하여 로그 및 텔레그램 시작 메시지에 표시, 인스턴스 식별을 돕습니다.

### `system.register_chat_authorization_handler` / `system.register_system_handlers`
- `group=-2`에서 수신 `update.effective_chat.id`가 `telegram.txt`에 설정된 `chat_id`와
  일치하는지 검증하며, 불일치 시 모든 후속 핸들러 실행을 중단합니다.
- `/system_on`, `/system_off`, `/system_status` 명령을 등록합니다.
- OFF 상태에서는 대소문자와 무관하게 `/portfolio`, `/strategy`, `/rebalance`,
  `/daily_report` 등 trading runtime이 필요한 명령과 관련 콜백을 실행하지 않고
  `/system_on` 안내를 보냅니다.

### `initialize_telegram` 내부 `run_bot`
`initialize_telegram()` 안에서 정의되는 중첩 함수로, 실제 비동기 루프를 관리합니다. `asyncio.new_event_loop()`를 사용하여 스레드 안전성을 확보합니다.

### `shutdown_telegram`
프로세스 종료 시 봇을 안전하게 정지시키고 종료 메시지를 전송합니다.

## Configuration (`telegram.txt`)

```text
bot_token,chat_id
```

## Usage Example (사용 예시)

```python
from interfaces.telegram.bot import initialize_telegram

# Production composition is owned by main.py; do not construct it here.
```
