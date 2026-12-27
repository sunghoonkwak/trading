# Trading Credentials (`src/infrastructure/credentials.py`)

Handles encrypted credential loading shared by KIS and Toss integrations.

Runtime files live under `~/KIS_config/`:

| File | Purpose |
| --- | --- |
| `password.txt` | Passphrase used to derive the Fernet key |
| `credentials.enc` | Encrypted KIS/Toss credentials |
| `KISYYYYMMDD` | KIS access token cache |
| `TOSSYYYYMMDD_HHMMSS.json` | Toss access token cache |

During Toss token initialization, `infrastructure.toss.auth` checks expiration
before reusing a cached token and reissues a fresh token when the latest
`TOSSYYYYMMDD_*.json` file is expired or within the safety margin. At runtime,
`load_access_token()` also refreshes expired tokens automatically.

Telegram failure alerts are sent at the `infrastructure.toss.client.request_json()`
boundary only when a Toss API call ultimately fails, ensuring holdings,
buying-power, and order query errors reach the operator.

`credentials.enc` supports two comma-separated encrypted payload formats:

```text
KIS_APP_KEY,KIS_APP_SECRET,KIS_HTS_ID
KIS_APP_KEY,KIS_APP_SECRET,KIS_HTS_ID,TOSS_CLIENT_ID,TOSS_CLIENT_SECRET
```

The 3-field format preserves backward compatibility for KIS-only setups; Toss
integrations require the 5-field format.

To generate or replace `credentials.enc` and `password.txt`, run:

```bash
venv/bin/python scripts/generate_credentials.py
```
