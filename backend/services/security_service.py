import base64
import hashlib
import hmac
import json
import time
from typing import Optional, Dict, Any
from fastapi import Request, HTTPException
from config import SECRET_KEY, TOKEN_EXPIRE_MINUTES


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("utf-8")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(user_info: Dict[str, Any], expires_minutes: int = TOKEN_EXPIRE_MINUTES) -> str:
    """
    Genera un token de sesión firmado con HMAC-SHA256 con expiración controlada.
    """
    now = int(time.time())
    payload = {
        "sub": str(user_info.get("id") or ""),
        "email": str(user_info.get("email") or ""),
        "name": str(user_info.get("name") or ""),
        "role": str(user_info.get("role") or "tenant"),
        "is_superadmin": bool(user_info.get("is_superadmin", False)),
        "iat": now,
        "exp": now + (expires_minutes * 60),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    sig = hmac.new(SECRET_KEY.encode("utf-8"), payload_b64.encode("utf-8"), hashlib.sha256).digest()
    sig_b64 = _b64url_encode(sig)
    return f"{payload_b64}.{sig_b64}"


def verify_access_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    Valida la firma HMAC-SHA256 y vigencia temporal de un token de sesión.
    """
    if not token or not isinstance(token, str):
        return None
    parts = token.strip().split(".")
    if len(parts) != 2:
        return None

    payload_b64, sig_b64 = parts
    try:
        expected_sig = hmac.new(
            SECRET_KEY.encode("utf-8"),
            payload_b64.encode("utf-8"),
            hashlib.sha256
        ).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def extract_bearer_token(request: Optional[Request]) -> Optional[str]:
    if request is None:
        return None
    auth_header = request.headers.get("Authorization") or request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


def get_optional_user(request: Request) -> Optional[Dict[str, Any]]:
    """Retorna el usuario autenticado si existe un token Bearer válido, o None."""
    token = extract_bearer_token(request)
    return verify_access_token(token)


def require_authenticated_user(request: Request) -> Dict[str, Any]:
    """Exige un token Bearer válido para operar."""
    user = get_optional_user(request)
    if not user:
        raise HTTPException(
            status_code=401,
            detail="Sesión no autenticada o expirada. Inicia sesión nuevamente."
        )
    return user


def require_admin(request: Request) -> Dict[str, Any]:
    """
    Dependencia estricta para rutas exclusivas de Administración (ej. Trazabilidad).
    Rechaza con 401 si no hay sesión y con 403 si el rol es residente o público.
    """
    user = require_authenticated_user(request)
    role = (user.get("role") or "").lower()
    if role not in ("admin", "superadmin"):
        raise HTTPException(
            status_code=403,
            detail="Acceso denegado: este módulo de trazabilidad es exclusivo para administradores."
        )
    return user
