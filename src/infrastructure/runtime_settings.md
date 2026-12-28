# Runtime Settings (`src/infrastructure/runtime_settings.py`)

Defines application-wide runtime defaults shared across packages. Domain- and
broker-specific contracts remain in their owning packages (`domain.strategy.constants`,
`infrastructure.kis.constants`).

## Key Constants

- `CONFIG_ROOT`: Default private configuration directory (`~/KIS_config`).
- `DEFAULT_HOST` / `DEFAULT_WEB_PORT`: FastAPI web dashboard bind address
  (`"0.0.0.0"`) and port (`8080`).
- `DEFAULT_USD_KRW_EXCHANGE_RATE`: Fallback USD/KRW exchange rate (`1500.0`)
  used when archived portfolio history lacks an exchange rate.
- `API_TIMEOUT_SHORT`: Default timeout (`30.0` seconds) applied to `requests`
  calls without an explicit `timeout`.
- `ENV_TRUE_VALUES` / `ENV_FALSE_VALUES`: Shared string sets for interpreting
  boolean environment feature flags consistently across modules.
- Broker feature flags: `is_kis_rest_api_enabled()`, `is_kis_domestic_enabled()`,
  `is_toss_websocket_enabled()`, `is_kis_market_ws_enabled()`, and
  `is_toss_buy_warning_guard_enabled()`.

## Usage Example

```python
import os
from infrastructure.runtime_settings import CONFIG_ROOT

config_path = os.path.join(CONFIG_ROOT, "strategy_config.json")
```
