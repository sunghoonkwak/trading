from application.ports import CorrelationId, OperationResult, redact_value


def test_operation_result_preserves_safe_outcome_and_correlation():
    result = OperationResult(value={"status": "accepted"}, correlation_id=CorrelationId("c-1"))

    assert result.success is True
    assert result.ambiguous is False
    assert result.correlation_id == "c-1"


def test_redaction_masks_credentials_and_account_values_recursively():
    payload = {
        "authorization": "Bearer secret-token",
        "account_number": "12345678",
        "orderId": "20260701-secret-order",
        "ctx_area_fk100": "cursor-with-acct",
        "nested": {"app_key": "key", "ODER_NO": "0001234567", "symbol": "SOXL"},
    }

    assert redact_value(payload) == {
        "authorization": "***",
        "account_number": "***",
        "orderId": "***",
        "ctx_area_fk100": "***",
        "nested": {"app_key": "***", "ODER_NO": "***", "symbol": "SOXL"},
    }
