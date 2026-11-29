import hashlib
import hmac
import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerificationError, InvalidHashError

# Argon2id: 64 MiB, three iterations, four lanes, 32-byte hash, 16-byte salt.
password_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4,
                                 hash_len=32, salt_len=16, type=Type.ID)
DUMMY_HASH = password_hasher.hash(secrets.token_urlsafe(32))


def verify_password(encoded, password):
    try:
        return password_hasher.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False


def new_token():
    return secrets.token_urlsafe(32)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(token):
    # Domain separation: CSRF token cannot be used as a session credential.
    return hmac.new(token.encode(), b'mock-kb:csrf:v1', hashlib.sha256).hexdigest()
