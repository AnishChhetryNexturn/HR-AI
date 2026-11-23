import base64
import hashlib
import hmac
import json


class JwtAuthenticator:
    """Minimal HS256 JWT verifier using a secret supplied at runtime."""

    def __init__(self, secret: str) -> None:
        if not secret:
            raise ValueError("JWT secret must be supplied through the environment")
        self._secret = secret.encode()

    def authenticate(self, credential: str | None) -> str:
        if not credential:
            raise PermissionError("Bearer token is required")
        parts = credential.split(".")
        if len(parts) != 3:
            raise PermissionError("Malformed bearer token")
        header, payload, signature = parts
        signing_input = f"{header}.{payload}".encode()
        expected = hmac.new(self._secret, signing_input, hashlib.sha256).digest()
        try:
            header_data = json.loads(base64.urlsafe_b64decode(header + "=" * (-len(header) % 4)))
            supplied = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        except (ValueError, json.JSONDecodeError) as exc:
            raise PermissionError("Malformed bearer token") from exc
        if not isinstance(header_data, dict) or header_data.get("alg") != "HS256":
            raise PermissionError("Bearer token must use HS256")
        if not hmac.compare_digest(expected, supplied):
            raise PermissionError("Invalid bearer token signature")
        if not isinstance(claims, dict) or not isinstance(claims.get("sub"), str):
            raise PermissionError("Bearer token has no employee subject")
        subject = claims.get("sub")
        if not isinstance(subject, str):
            raise PermissionError("Bearer token has no employee subject")
        return subject
