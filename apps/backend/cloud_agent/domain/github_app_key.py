"""The private key of the GitHub App."""

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key


def key_text(entered: str) -> str:
    """The PEM text in what was entered or mounted.

    A key pasted into an environment variable usually arrives with escaped newlines; PEM parsing
    fails on those in a way that is tedious to diagnose.
    """
    return entered.replace("\\n", "\n").strip()


def load_app_key(pem: str) -> RSAPrivateKey:
    """Parse the key, raising where the App cannot sign with it."""
    key = load_pem_private_key(pem.encode(), password=None)
    if not isinstance(key, RSAPrivateKey):
        raise ValueError("it is not an RSA key")
    return key


def is_app_key(entered: str) -> bool:
    """Whether the App can sign with what was entered or mounted."""
    try:
        load_app_key(key_text(entered))
    except Exception:
        # The parser raises several kinds of errors, and each of them means no.
        return False
    return True
