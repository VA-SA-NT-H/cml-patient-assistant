from cryptography.fernet import Fernet
import os
from dotenv import load_dotenv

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
