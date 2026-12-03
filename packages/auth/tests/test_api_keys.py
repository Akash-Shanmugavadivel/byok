from byok_auth.api_keys import generate_key, lookup_prefix, verify_key


def test_secure_key_material_and_validation() -> None:
    first, second = generate_key(), generate_key()
    assert first.secret != second.secret and first.prefix != second.prefix
    assert lookup_prefix(first.secret) == first.prefix
    assert first.secret not in repr(first) and first.digest not in repr(first)
    assert verify_key(first.secret, first.digest)
    assert not verify_key(second.secret, first.digest)
    assert not verify_key(first.secret, None)
    assert not verify_key("byok_live_invalid", first.digest)
