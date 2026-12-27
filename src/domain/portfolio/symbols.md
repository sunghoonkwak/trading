# Portfolio Symbol Classification (`src/domain/portfolio/symbols.py`)

Pure market/currency classification helpers supporting both legacy 6-digit and
modern alphanumeric KRX stock codes (such as `0101N0`).

## Responsibilities

- `is_krx_symbol(symbol)`: checks whether a ticker matches the 6-character
  alphanumeric KRX symbol format.
- `is_kr_asset(*, ticker, currency, market)`: determines whether an asset is
  Korean (KRW-denominated) by prioritizing explicit currency/market metadata
  (`KRW`, `KR`, `KOSPI`, `KOSDAQ`, `KRX`, `KONEX` vs. `USD`, `US`, `NASDAQ`,
  `NYSE`, `AMEX`) and falling back to `is_krx_symbol(ticker)`.
