from byok_config import Settings


def test_secrets_are_masked_in_repr() -> None:
    settings = Settings(
        postgres_dsn="postgresql+asyncpg://user:secret@db:5432/byok",
        redis_url="redis://:secret@cache:6379/0",
    )

    representation = repr(settings)
    assert "user:secret" not in representation
    assert ":secret@cache" not in representation
    assert "**********" in representation
