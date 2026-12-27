# Toss Authentication Adapter

`infrastructure.toss.auth`는 OAuth token 발급, 저장, 만료 확인, 재발급
(`refresh_access_token`)을 담당한다. private config root와 credential loader는
`configure_auth_configuration()`으로 composition root가 주입한다.

`refresh_access_token()`은 프로세스 전역 락으로 동시 401 재발급 폭주를
방지하며, 이미 다른 스레드가 새 토큰을 발급해 저장한 경우 그 토큰을 재사용한다.

구성이 없는 adapter는 token 또는 credential 파일을 추측해서 읽지 않고
fail-closed 한다. `src/main.py`는 Toss startup 전에 이 collaborator를
조립한다.

Private configuration collaborator는 `src/main.py`가 등록하며, adapter를
직접 사용하는 모든 consumer는 이를 거쳐야 한다.
