from byok_auth.passwords import hash_password, verify_password


def test_password_hashing_and_verification() -> None:
    password = "a-long-learning-password"
    first = hash_password(password)
    second = hash_password(password)
    assert first.startswith("$argon2id$")
    assert first != second
    assert password not in first
    assert verify_password(password, first)
    assert not verify_password("incorrect", first)
    assert not verify_password(password, None)
    assert not verify_password(password, "corrupt-hash")
