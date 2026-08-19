# Strategy Broker Service (`src/application/strategy_broker.py`)

`StrategyBrokerService`는 브로커별 strategy runtime에 KIS/Toss 주문 port를
연결하는 application orchestration입니다.

- `configured_strategy_broker_names()`는 `strategy_brokers`에서 활성 broker를
  찾고, `scoped_strategy_config()`는 해당 broker의 설정만 기존 전략 실행기가
  읽는 형태로 변환합니다.
- 허용 broker는 `kis`, `toss`입니다. 이전 단일 `strategy_broker` 포맷은
  호환 입력으로 계속 읽습니다.
- `strategy_brokers` 키가 존재하지만 객체가 아니면 legacy 포맷으로
  간주하지 않고 설정 오류로 거부합니다.
- 설정 읽기와 KIS/Toss의 매수 가능 금액·주문 함수는 composition root가
  주입합니다.
- API 필드와 주문 변환은 각 infrastructure broker adapter가 계속 담당합니다.

이 서비스는 configuration 파일이나 concrete broker adapter를 import하지
않습니다.
