import datetime
import hashlib
import json
import uuid
from typing import Optional, Dict, Any, Tuple
from fastapi import Request
from sqlalchemy.orm import Session

from models import AuditLog, ActivityLog
from services.security_service import get_optional_user


def get_rd_now() -> datetime.datetime:
    """Hora oficial de República Dominicana (UTC-4)."""
    return datetime.datetime.utcnow() - datetime.timedelta(hours=4)


def extract_client_meta(request: Optional[Request]) -> Tuple[str, str]:
    """Extrae IP real (compatible con proxy de Cloud Run) y User-Agent."""
    if request is None:
        return "127.0.0.1", "Sistema / Tarea Interna"

    forwarded = request.headers.get("x-forwarded-for") or request.headers.get("X-Forwarded-For")
    if forwarded:
        ip = forwarded.split(",")[0].strip()[:64]
    elif request.client and request.client.host:
        ip = str(request.client.host)[:64]
    else:
        ip = "Desconocida"

    ua = (request.headers.get("user-agent") or "Navegador Web")[:250]
    return ip, ua


def extract_actor(
    request: Optional[Request],
    fallback_actor: Optional[Dict[str, Any]] = None
) -> Tuple[Optional[str], str, Optional[str], str]:
    """Identifica al usuario actor desde el token Bearer o fallback."""
    if request is not None:
        token_user = get_optional_user(request)
        if token_user:
            return (
                token_user.get("sub"),
                token_user.get("name") or token_user.get("email") or "Usuario Autenticado",
                token_user.get("email"),
                token_user.get("role") or "user",
            )

    if fallback_actor:
        return (
            fallback_actor.get("id") or fallback_actor.get("sub"),
            fallback_actor.get("name") or fallback_actor.get("email") or "Usuario",
            fallback_actor.get("email"),
            fallback_actor.get("role") or "user",
        )

    return None, "Visitante / Público", None, "public"


def _serialize_json(data: Any) -> Optional[str]:
    if data is None:
        return None
    if isinstance(data, str):
        return data
    try:
        return json.dumps(data, ensure_ascii=False, default=str)
    except Exception:
        return str(data)


def compute_audit_hash(
    prev_hash: str,
    event_uid: str,
    timestamp_local: str,
    actor_email: Optional[str],
    module: str,
    action: str,
    summary: str,
) -> str:
    """Calcula el hash SHA-256 encadenado para verificar la integridad de la bitácora."""
    raw = "|".join([
        prev_hash or "GENESIS",
        event_uid,
        timestamp_local,
        actor_email or "anonymous",
        module,
        action,
        summary,
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def record_audit(
    db: Session,
    module: str,
    action: str,
    summary: str,
    request: Optional[Request] = None,
    actor: Optional[Dict[str, Any]] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    before_data: Any = None,
    after_data: Any = None,
    severity: str = "INFO",
    also_activity_log: bool = False,
    activity_type: str = "system",
    commit: bool = False,
) -> Optional[AuditLog]:
    """
    Registra un evento inmutable de trazabilidad en la tabla `audit_logs`.
    """
    try:
        ip_address, user_agent = extract_client_meta(request)
        actor_id, actor_name, actor_email, actor_role = extract_actor(request, actor)

        now_utc = datetime.datetime.utcnow()
        now_rd = now_utc - datetime.timedelta(hours=4)
        timestamp_local = now_rd.strftime("%d/%m/%Y %I:%M:%S %p")
        event_uid = f"AUD-{now_rd.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

        last_entry = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
        prev_hash = last_entry.integrity_hash if last_entry else "GENESIS"

        integrity_hash = compute_audit_hash(
            prev_hash=prev_hash,
            event_uid=event_uid,
            timestamp_local=timestamp_local,
            actor_email=actor_email,
            module=module,
            action=action,
            summary=summary[:300],
        )

        entry = AuditLog(
            event_uid=event_uid,
            timestamp_utc=now_utc,
            timestamp_local=timestamp_local,
            actor_id=str(actor_id) if actor_id else None,
            actor_name=str(actor_name)[:120],
            actor_email=str(actor_email)[:120] if actor_email else None,
            actor_role=str(actor_role)[:30],
            module=str(module).upper()[:40],
            action=str(action).upper()[:50],
            entity_type=str(entity_type)[:50] if entity_type else None,
            entity_id=str(entity_id)[:80] if entity_id else None,
            summary=str(summary)[:300],
            before_data=_serialize_json(before_data),
            after_data=_serialize_json(after_data),
            ip_address=ip_address,
            user_agent=user_agent,
            severity=str(severity).upper()[:20],
            prev_hash=prev_hash,
            integrity_hash=integrity_hash,
        )
        db.add(entry)

        if also_activity_log:
            db.add(ActivityLog(
                title=str(summary)[:255],
                time="Hace un momento",
                activity_type=activity_type
            ))

        if commit:
            db.commit()
            db.refresh(entry)
        return entry
    except Exception as exc:
        # La auditoría nunca debe tumbar la operación principal si ocurre un fallo auxiliar
        print(f"[AuditService] Advertencia registrando evento ({module}/{action}): {exc}")
        return None


def verify_audit_chain(db: Session) -> Dict[str, Any]:
    """
    Verifica criptográficamente que ningún registro de `audit_logs` haya sido alterado.
    """
    rows = db.query(AuditLog).order_by(AuditLog.id.asc()).all()
    if not rows:
        return {"verified": True, "total_checked": 0, "broken_event_uid": None}

    expected_prev = "GENESIS"
    for row in rows:
        if row.prev_hash != expected_prev:
            return {"verified": False, "total_checked": len(rows), "broken_event_uid": row.event_uid}
        recomputed = compute_audit_hash(
            prev_hash=expected_prev,
            event_uid=row.event_uid,
            timestamp_local=row.timestamp_local,
            actor_email=row.actor_email,
            module=row.module,
            action=row.action,
            summary=row.summary,
        )
        if recomputed != row.integrity_hash:
            return {"verified": False, "total_checked": len(rows), "broken_event_uid": row.event_uid}
        expected_prev = row.integrity_hash

    return {"verified": True, "total_checked": len(rows), "broken_event_uid": None}
