from cryptography.fernet import Fernet
import logging
import os
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

load_dotenv()

_key = os.getenv("ENCRYPTION_KEY")
if not _key:
    raise RuntimeError(
        "ENCRYPTION_KEY environment variable is required. "
        "Generate one with: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
    )
if _key.strip().lower().startswith("your_") or _key.strip().lower() in (
    "changeme", "change_me", "replace_me"
):
    raise RuntimeError(
        "ENCRYPTION_KEY is a placeholder value. Generate a real one with: "
        "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
    )
try:
    fernet = Fernet(_key.encode())
except Exception as exc:  # invalid key material
    raise RuntimeError(
        "ENCRYPTION_KEY is not a valid Fernet key. Generate one with: "
        "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
    ) from exc


def encrypt_value(plaintext: str) -> str:
    """Encrypt a string value using Fernet symmetric encryption."""
    if plaintext is None:
        raise ValueError("Cannot encrypt None; pass an empty string instead")
    return fernet.encrypt(str(plaintext).encode()).decode()


def decrypt_value(ciphertext: str) -> str:
    """Decrypt a Fernet-encrypted string value."""
    return fernet.decrypt(ciphertext.encode()).decode()


def is_encrypted_value(value) -> bool:
    """True if value looks like a Fernet token (version byte 0x80 -> 'gAAAA...')."""
    return isinstance(value, str) and value.startswith("gAAAA")


def encrypt_optional(value):
    """Encrypt a nullable free-text field; None stays None."""
    if value is None:
        return None
    return encrypt_value(value)


def decrypt_maybe(value):
    """Dual-read decrypt: Fernet tokens decrypt, legacy plaintext passes through.

    None/empty values return unchanged. Tokens that fail to decrypt
    (e.g. after a key change) also return unchanged rather than raising,
    so reads never crash during the encryption migration window.
    """
    if not value or not is_encrypted_value(value):
        return value
    try:
        return decrypt_value(value)
    except Exception:
        logger.warning(
            "decrypt_maybe: token failed to decrypt (returning raw value); "
            "check ENCRYPTION_KEY rotation"
        )
        return value
