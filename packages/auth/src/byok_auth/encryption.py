import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class EncryptionUnavailable(ValueError):
    pass


class EnvelopeCipher:
    """Per-record random data key, wrapped by an operator-supplied AES-256 master key."""

    def __init__(self, master_key: str | None) -> None:
        try:
            decoded = base64.b64decode(master_key or "", altchars=b"-_", validate=True)
        except (ValueError, binascii.Error):
            decoded = b""
        if len(decoded) != 32:
            raise EncryptionUnavailable(
                "Configure BYOK_PROVIDER_MASTER_KEY with a base64 32-byte key"
            )
        self.master = AESGCM(decoded)

    def encrypt(self, plaintext: str, *, aad: bytes) -> bytes:
        data_key = AESGCM.generate_key(bit_length=256)
        wrap_nonce, data_nonce = os.urandom(12), os.urandom(12)
        wrapped = self.master.encrypt(wrap_nonce, data_key, aad)
        ciphertext = AESGCM(data_key).encrypt(data_nonce, plaintext.encode(), aad)
        return b"\x01" + wrap_nonce + wrapped + data_nonce + ciphertext

    def decrypt(self, envelope: bytes, *, aad: bytes) -> str:
        try:
            if len(envelope) < 89 or envelope[0] != 1:
                raise ValueError("Invalid envelope")
            key = self.master.decrypt(envelope[1:13], envelope[13:61], aad)
            return AESGCM(key).decrypt(envelope[61:73], envelope[73:], aad).decode()
        except (InvalidTag, ValueError, UnicodeError) as exc:
            raise EncryptionUnavailable("Provider credentials could not be decrypted") from exc
