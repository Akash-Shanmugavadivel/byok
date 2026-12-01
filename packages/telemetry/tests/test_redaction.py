import logging

from byok_telemetry.setup import SecretRedactionFilter


def test_filter_redacts_known_api_key_shapes() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="key=byok_live_supersecret authorization=Bearer-token sk-providersecret123",
        args=(),
        exc_info=None,
    )

    SecretRedactionFilter().filter(record)

    assert "supersecret" not in record.getMessage()
    assert "providersecret" not in record.getMessage()
    assert record.getMessage().count("[REDACTED]") == 3
