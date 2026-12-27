# Telegram System Commands (`src/interfaces/telegram/system.py`)

Trading runtime 생명주기를 Telegram에서 제어하는 명령 모듈입니다.
`RuntimeController`는 `main.py`가 `RuntimeCommandHandler` factory에 주입하므로,
Telegram 명령은 core callback registry나 module-global 상태에 의존하지 않습니다.

## Core Logic

1. **초기 OFF 안내**: Docker 컨테이너가 시작되면 Telegram bot만 켜지고
   trading runtime은 OFF입니다. 초기 안내 메시지는 `/system_on`과
   `/system_status`만 보여줍니다.
2. **ON 안내**: `/system_on` 성공 뒤에는 기존 portfolio/strategy/rebalance
   명령 목록과 `/system_off`, `/system_status`를 함께 안내합니다.
3. **OFF 상태 차단 및 인가 가드**: `group=-2`에서 설정된 `chat_id` 외의
   수신 업데이트를 차단하고, Trading runtime이 OFF이면 대소문자와 무관하게
   runtime이 필요한 명령과 콜백(`port_`, `strategy_`, `reb_`,
   `clear_strategy_history_`)을 차단합니다. 확인 대기 상태는 만료 시각을 함께
   기록하여 타임아웃 후 `/system_off`가 영구 차단되지 않도록 해제됩니다.

## Commands

- `/system_on`: KIS, Toss, scheduler, web dashboard runtime을 시작합니다.
- `/system_off`: KIS/WebSocket/scheduler runtime을 중지하고 Telegram은
  유지합니다.
- `/system_status`: 현재 trading runtime 상태를 확인합니다.
