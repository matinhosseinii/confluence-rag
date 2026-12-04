import hashlib
import hmac
import time

TIMESTAMP_HEADER = 'X-Mock-KB-Webhook-Timestamp'
SIGNATURE_HEADER = 'X-Mock-KB-Webhook-Signature'
DELIVERY_HEADER = 'X-Mock-KB-Webhook-Delivery'


def signature(secret: str, timestamp: str, payload: bytes) -> str:
    digest = hmac.new(secret.encode('utf-8'), timestamp.encode('ascii') + b'.' + payload,
                      hashlib.sha256).hexdigest()
    return 'v1=' + digest


def verify(payload: bytes, timestamp: str, supplied_signature: str, secrets: list[str],
           validity_window_seconds: int, now_seconds: int | None = None) -> bool:
    try:
        sent_at = int(timestamp)
    except (TypeError, ValueError):
        return False
    current = int(time.time()) if now_seconds is None else now_seconds
    if abs(current - sent_at) > validity_window_seconds:
        return False
    # Evaluate every configured secret so rotation does not expose which key matched.
    matched = False
    for secret in secrets:
        matched = hmac.compare_digest(signature(secret, timestamp, payload), supplied_signature) or matched
    return matched
