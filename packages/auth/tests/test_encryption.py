import base64
import os

import pytest
from byok_auth.encryption import EncryptionUnavailable, EnvelopeCipher


def test_envelope_encryption_binds_tenant_and_detects_tampering() -> None:
    master = base64.b64encode(os.urandom(32)).decode()
    cipher = EnvelopeCipher(master)
    first = cipher.encrypt("aws-secret", aad=b"org:a:gateway:b")
    second = cipher.encrypt("aws-secret", aad=b"org:a:gateway:b")
    assert first != second and b"aws-secret" not in first
    assert cipher.decrypt(first, aad=b"org:a:gateway:b") == "aws-secret"
    with pytest.raises(EncryptionUnavailable):
        cipher.decrypt(first, aad=b"org:other:gateway:b")
    with pytest.raises(EncryptionUnavailable):
        cipher.decrypt(first[:-1] + bytes([first[-1] ^ 1]), aad=b"org:a:gateway:b")
    with pytest.raises(EncryptionUnavailable):
        EnvelopeCipher(None)
