import csv
import io
import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database import get_db
from models import AuditLog
from services.security_service import require_admin
from services.audit_service import verify_audit_chain, get_rd_now

router = APIRouter(prefix="/api/admin/audit-logs", tags=["Trazabilidad & Auditoría (Solo Admin)"])


def _serialize_audit(row: AuditLog) -> dict:
    return {
        "id": row.id,
        "event_uid": row.event_uid,
        "timestamp_utc": row.timestamp_utc.isoformat() if row.timestamp_utc else None,
        "timestamp_local": row.timestamp_local,
        "actor_id": row.actor_id,
        "actor_name": row.actor_name,
        "actor_email": row.actor_email,
        "actor_role": row.actor_role,
        "module": row.module,
        "action": row.action,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "summary": row.summary,
        "before_data": row.before_data,
        "after_data": row.after_data,
        "ip_address": row.ip_address,
        "user_agent": row.user_agent,
        "severity": row.severity,
        "prev_hash": row.prev_hash,
        "integrity_hash": row.integrity_hash,
    }


def _apply_filters(
    query,
    module: Optional[str] = None,
    severity: Optional[str] = None,
    actor: Optional[str] = None,
    search: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
):
    if module and module.upper() != "ALL":
        query = query.filter(AuditLog.module == module.upper())
    if severity and severity.upper() != "ALL":
        query = query.filter(AuditLog.severity == severity.upper())
    if actor and actor.strip():
        pattern = f"%{actor.strip()}%"
        query = query.filter(
            or_(
                AuditLog.actor_name.ilike(pattern),
                AuditLog.actor_email.ilike(pattern),
                AuditLog.actor_role.ilike(pattern),
            )
        )
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                AuditLog.event_uid.ilike(pattern),
                AuditLog.summary.ilike(pattern),
                AuditLog.action.ilike(pattern),
                AuditLog.entity_id.ilike(pattern),
                AuditLog.actor_name.ilike(pattern),
                AuditLog.actor_email.ilike(pattern),
                AuditLog.ip_address.ilike(pattern),
            )
        )
    if date_from:
        try:
            dt_from = datetime.datetime.strptime(date_from, "%Y-%m-%d")
            query = query.filter(AuditLog.timestamp_utc >= dt_from + datetime.timedelta(hours=4))
        except ValueError:
            pass
    if date_to:
        try:
            dt_to = datetime.datetime.strptime(date_to, "%Y-%m-%d") + datetime.timedelta(days=1)
            query = query.filter(AuditLog.timestamp_utc < dt_to + datetime.timedelta(hours=4))
        except ValueError:
            pass
    return query


@router.get("")
def list_audit_logs(
    module: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    actor: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """
    Lista los eventos de trazabilidad del sistema con filtros avanzados.
    Acceso restringido exclusivamente a roles `admin` y `superadmin`.
    """
    query = _apply_filters(
        db.query(AuditLog),
        module=module,
        severity=severity,
        actor=actor,
        search=search,
        date_from=date_from,
        date_to=date_to,
    )
    total = query.count()
    items = query.order_by(AuditLog.id.desc()).offset(offset).limit(limit).all()

    return {
        "success": True,
        "total": total,
        "limit": limit,
        "offset": offset,
        "requested_by": admin_user.get("email"),
        "items": [_serialize_audit(r) for r in items],
    }


@router.get("/stats")
def get_audit_stats(
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """
    Estadísticas gerenciales de trazabilidad y verificación de integridad criptográfica.
    """
    total = db.query(AuditLog).count()
    warnings = db.query(AuditLog).filter(AuditLog.severity == "WARNING").count()
    criticals = db.query(AuditLog).filter(AuditLog.severity == "CRITICAL").count()

    since_24h = datetime.datetime.utcnow() - datetime.timedelta(hours=24)
    last_24h = db.query(AuditLog).filter(AuditLog.timestamp_utc >= since_24h).count()

    distinct_actors = db.query(AuditLog.actor_email).filter(AuditLog.actor_email.isnot(None)).distinct().count()
    modules_raw = db.query(AuditLog.module).distinct().all()
    modules = sorted([m[0] for m in modules_raw if m[0]])

    chain_status = verify_audit_chain(db)

    return {
        "success": True,
        "total_events": total,
        "warnings_count": warnings,
        "critical_count": criticals,
        "security_alerts": warnings + criticals,
        "events_last_24h": last_24h,
        "distinct_actors": distinct_actors,
        "modules": modules,
        "chain_integrity": chain_status,
        "server_time_rd": get_rd_now().strftime("%d/%m/%Y %I:%M:%S %p"),
    }


@router.get("/export")
def export_audit_logs_csv(
    module: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    actor: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    date_from: Optional[str] = Query(None),
    date_to: Optional[str] = Query(None),
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """
    Exporta la bitácora de trazabilidad filtrada a CSV compatible con Excel (UTF-8 BOM).
    """
    query = _apply_filters(
        db.query(AuditLog),
        module=module,
        severity=severity,
        actor=actor,
        search=search,
        date_from=date_from,
        date_to=date_to,
    )
    rows = query.order_by(AuditLog.id.desc()).limit(2000).all()

    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM para Excel
    writer = csv.writer(buf)
    writer.writerow([
        "ID Evento",
        "Fecha/Hora (RD)",
        "Actor",
        "Correo Actor",
        "Rol",
        "Módulo",
        "Acción",
        "Tipo Entidad",
        "ID Entidad",
        "Resumen Operación",
        "Severidad",
        "IP Origen",
        "Navegador / Agente",
        "Hash Integridad SHA-256",
    ])
    for r in rows:
        writer.writerow([
            r.event_uid,
            r.timestamp_local,
            r.actor_name,
            r.actor_email or "",
            r.actor_role,
            r.module,
            r.action,
            r.entity_type or "",
            r.entity_id or "",
            r.summary,
            r.severity,
            r.ip_address or "",
            r.user_agent or "",
            r.integrity_hash,
        ])

    filename = f"Trazabilidad_Jardines_del_Cerro_{get_rd_now().strftime('%Y%m%d_%H%M')}.csv"
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{event_uid}")
def get_audit_detail(
    event_uid: str,
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Retorna el detalle completo (incluyendo Before/After JSON) de un registro."""
    row = db.query(AuditLog).filter(AuditLog.event_uid == event_uid).first()
    if not row:
        raise HTTPException(status_code=404, detail="Registro de trazabilidad no encontrado.")
    return {"success": True, "item": _serialize_audit(row)}
