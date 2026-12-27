# API References

This directory stores API reference material that is useful during local
development.

## Toss Invest Open API

- `toss-openapi.json`: current Toss Invest REST OpenAPI 3.1 schema (v1.2.32).
- `toss-asyncapi.json`: current Toss Invest WebSocket AsyncAPI 3.0 schema
  (v1.2.3, `wss://openapi-ws.tossinvest.com/ws/v1`).
- Use these schemas before editing `src/infrastructure/toss/` helpers or
  app-owned Toss integrations.
- Confirm endpoint path, HTTP method, request `Content-Type`, required headers,
  WebSocket topics, and response fields from the schemas instead of guessing
  from previous code.

The checked-in schema uses example values only. Do not add runtime credentials,
tokens, account numbers, or live payload dumps to this directory.
