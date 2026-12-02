import base64
import datetime
import hashlib
import hmac
import io
import json
import secrets
import struct
import time
import uuid
from typing import List, Optional, Tuple
from sqlalchemy.orm import Session

from models import User, TwoFactorChallenge

try:
    import pyotp
except ImportError:
    pyotp = None

try:
    import qrcode
except ImportError:
    qrcode = None


ISSUER_NAME = "Jardines del Cerro IV"


def generate_totp_secret() -> str:
    """Genera un secreto Base32 de 160 bits compatible con RFC 6238."""
    if pyotp is not None:
        return pyotp.random_base32()
    return base64.b32encode(secrets.token_bytes(20)).decode("utf-8").rstrip("=")


def build_otpauth_uri(email: str, secret: str) -> str:
    if pyotp is not None:
        return pyotp.totp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER_NAME)
    from urllib.parse import quote
    label = quote(f"{ISSUER_NAME}:{email}")
    issuer = quote(ISSUER_NAME)
    return f"otpauth://totp/{label}?secret={secret}&issuer={issuer}&digits=6&period=30"


def generate_qr_data_uri(otpauth_uri: str) -> Optional[str]:
    """Genera un código QR en formato PNG Data URI (Base64) para escanear con App Autenticadora."""
    if qrcode is None:
        return None
    qr = qrcode.QRCode(version=1, box_size=7, border=2)
    qr.add_data(otpauth_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#1B3B36", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{b64}"


def _totp_code_for_counter(secret: str, counter: int) -> str:
    padded = secret.upper() + "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(padded, casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{code_int % 1_000_000:06d}"


def verify_totp_code(secret: str, code: str, valid_window: int = 1) -> bool:
    """Valida un código TOTP de 6 dígitos con tolerancia de ±1 ventana de 30s."""
    clean = (code or "").strip().replace(" ", "").replace("-", "")
    if not clean or not clean.isdigit() or len(clean) != 6 or not secret:
        return False

    if pyotp is not None:
        try:
            totp = pyotp.TOTP(secret)
            return bool(totp.verify(clean, valid_window=valid_window))
        except Exception:
            pass

    current_counter = int(time.time() // 30)
    for offset in range(-valid_window, valid_window + 1):
        expected = _totp_code_for_counter(secret, current_counter + offset)
        if hmac.compare_digest(expected, clean):
            return True
    return False


def generate_email_otp() -> str:
    """Genera un código numérico seguro de 6 dígitos para envío por correo."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_code(code: str) -> str:
    clean = (code or "").strip().upper().replace(" ", "")
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()


def generate_backup_codes(count: int = 6) -> Tuple[List[str], str]:
    """
    Genera códigos de respaldo de un solo uso y devuelve (códigos_planos, json_hashes).
    """
    plain_codes = []
    hashed_codes = []
    for _ in range(count):
        part_a = secrets.token_hex(2).upper()
        part_b = secrets.token_hex(2).upper()
        code = f"JDC-{part_a}-{part_b}"
        plain_codes.append(code)
        hashed_codes.append(hash_code(code))
    return plain_codes, json.dumps(hashed_codes)


def verify_and_consume_backup_code(db: Session, user: User, provided_code: str) -> bool:
    """Verifica un código de respaldo y lo invalida permanentemente si es correcto."""
    if not user or not user.two_factor_backup_codes:
        return False
    try:
        hashes: List[str] = json.loads(user.two_factor_backup_codes)
    except Exception:
        return False

    target_hash = hash_code(provided_code)
    for idx, stored in enumerate(hashes):
        if hmac.compare_digest(stored, target_hash):
            hashes.pop(idx)
            user.two_factor_backup_codes = json.dumps(hashes)
            db.commit()
            return True
    return False


def create_2fa_challenge(
    db: Session,
    user: User,
    method: str,
    plain_email_code: Optional[str] = None,
    ttl_minutes: int = 5
) -> TwoFactorChallenge:
    """Crea un reto temporal de 2FA en base de datos."""
    # Invalidar retos previos pendientes del mismo usuario
    db.query(TwoFactorChallenge).filter(
        TwoFactorChallenge.user_id == user.id,
        TwoFactorChallenge.used == False
    ).update({"used": True})

    challenge_id = f"2fa-{uuid.uuid4().hex}"
    expires = datetime.datetime.utcnow() + datetime.timedelta(minutes=ttl_minutes)
    challenge = TwoFactorChallenge(
        id=challenge_id,
        user_id=user.id,
        user_email=user.email,
        user_role=user.role,
        method=method,
        email_code_hash=hash_code(plain_email_code) if plain_email_code else None,
        attempts=0,
        max_attempts=5,
        used=False,
        expires_at=expires,
    )
    db.add(challenge)
    db.commit()
    db.refresh(challenge)
    return challenge
