from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Body
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database import get_db
from services.security_service import require_admin
from services.audit_service import record_audit, get_rd_now
from services.backup_service import (
    get_database_tables_summary,
    generate_sql_dump,
    save_sql_backup_file,
    list_saved_backups,
    resolve_backup_file,
    restore_from_sql_content,
)

router = APIRouter(prefix="/api/admin/backups", tags=["Respaldos & Backups .SQL (Solo Admin)"])


class BackupCreateRequest(BaseModel):
    label: Optional[str] = "manual"
    note: Optional[str] = ""


@router.get("")
def list_backups(
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Lista los respaldos .sql almacenados y el resumen actual de la base de datos."""
    return {
        "success": True,
        "db_summary": get_database_tables_summary(db),
        "backups": list_saved_backups(),
    }


@router.post("/create")
def create_server_backup(
    request: Request,
    payload: Optional[BackupCreateRequest] = Body(default=None),
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Genera un archivo de respaldo .sql y lo guarda en el historial del servidor."""
    actor_email = admin_user.get("email") or "admin@jardinesdelcerro.do"
    label = (payload.label if payload and payload.label else "manual")
    note = (payload.note if payload and payload.note else "")

    backup_info = save_sql_backup_file(
        db=db,
        actor_email=actor_email,
        label=label,
        note=note,
    )
    record_audit(
        db=db,
        module="BACKUPS",
        action="BACKUP_CREATED",
        summary=f"Respaldo SQL generado en servidor: {backup_info['filename']} ({backup_info['rows_count']} registros)",
        request=request,
        actor=admin_user,
        entity_type="BackupSQL",
        entity_id=backup_info["filename"],
        after_data={"size_bytes": backup_info["size_bytes"], "sha256": backup_info["sha256"]},
        severity="INFO",
        also_activity_log=True,
        activity_type="system",
        commit=True,
    )
    return {"success": True, "backup": backup_info}


@router.get("/export-now")
def export_live_sql_backup(
    request: Request,
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Genera en vivo un respaldo completo de la base de datos y lo descarga como archivo .sql."""
    actor_email = admin_user.get("email") or "admin@jardinesdelcerro.do"
    now_rd = get_rd_now()
    filename = f"Backup_Jardines_del_Cerro_IV_{now_rd.strftime('%Y%m%d_%H%M%S')}.sql"

    sql_content, meta = generate_sql_dump(db, actor_email=actor_email, note="Descarga directa desde panel administrativo")
    record_audit(
        db=db,
        module="BACKUPS",
        action="BACKUP_DOWNLOADED_LIVE",
        summary=f"Respaldo completo .sql descargado al instante: {filename} ({meta['rows_count']} registros)",
        request=request,
        actor=admin_user,
        entity_type="BackupSQL",
        entity_id=filename,
        after_data={"size_bytes": meta["size_bytes"], "sha256": meta["sha256"]},
        severity="INFO",
        commit=True,
    )
    return Response(
        content=sql_content.encode("utf-8"),
        media_type="application/sql; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/download/{filename}")
def download_saved_backup(
    filename: str,
    request: Request,
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Descarga un archivo .sql específico guardado previamente en el servidor."""
    try:
        target = resolve_backup_file(filename)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except FileNotFoundError as fnf:
        raise HTTPException(status_code=404, detail=str(fnf))

    record_audit(
        db=db,
        module="BACKUPS",
        action="BACKUP_DOWNLOADED",
        summary=f"Archivo de respaldo descargado: {target.name}",
        request=request,
        actor=admin_user,
        entity_type="BackupSQL",
        entity_id=target.name,
        severity="INFO",
        commit=True,
    )
    return Response(
        content=target.read_bytes(),
        media_type="application/sql; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{target.name}"'},
    )


@router.get("/preview/{filename}")
def preview_saved_backup(
    filename: str,
    admin_user: dict = Depends(require_admin),
):
    """Devuelve las primeras líneas del archivo .sql para inspección rápida en pantalla."""
    try:
        target = resolve_backup_file(filename)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except FileNotFoundError as fnf:
        raise HTTPException(status_code=404, detail=str(fnf))

    full_text = target.read_text(encoding="utf-8", errors="replace")
    lines = full_text.splitlines()
    preview_lines = lines[:140]
    return {
        "success": True,
        "filename": target.name,
        "total_lines": len(lines),
        "truncated": len(lines) > 140,
        "preview": "\n".join(preview_lines),
    }


@router.post("/restore/file/{filename}")
def restore_from_saved_file(
    filename: str,
    request: Request,
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Restaura la base de datos a partir de un respaldo .sql guardado en el servidor."""
    try:
        target = resolve_backup_file(filename)
        sql_text = target.read_text(encoding="utf-8")
        res = restore_from_sql_content(db, sql_text, actor_email=admin_user.get("email") or "admin")
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except FileNotFoundError as fnf:
        raise HTTPException(status_code=404, detail=str(fnf))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error al restaurar respaldo .sql: {str(exc)}")

    from database import SessionLocal
    fresh_db = SessionLocal()
    try:
        record_audit(
            db=fresh_db,
            module="BACKUPS",
            action="BACKUP_RESTORED",
            summary=f"Base de datos restaurada desde snapshot servidor: {filename} (Pre-respaldo: {res['pre_restore_backup']})",
            request=request,
            actor=admin_user,
            entity_type="BackupSQL",
            entity_id=filename,
            after_data=res,
            severity="CRITICAL",
            also_activity_log=True,
            activity_type="security",
            commit=True,
        )
    finally:
        fresh_db.close()

    return {
        "success": True,
        "message": f"Base de datos restaurada correctamente desde '{filename}'. Se guardó respaldo preventivo '{res['pre_restore_backup']}'.",
        **res,
    }


@router.post("/restore/upload")
async def restore_from_uploaded_sql(
    request: Request,
    file: UploadFile = File(...),
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Restaura la base de datos subiendo un archivo .sql desde el ordenador del administrador."""
    if not file or not file.filename or not file.filename.lower().endswith(".sql"):
        raise HTTPException(status_code=400, detail="Debes subir un archivo válido con extensión .sql.")

    raw_bytes = await file.read()
    if len(raw_bytes) > 50 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="El archivo .sql excede el límite permitido (50 MB).")

    try:
        sql_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        sql_text = raw_bytes.decode("latin-1")

    try:
        res = restore_from_sql_content(db, sql_text, actor_email=admin_user.get("email") or "admin")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo restaurar el archivo .sql: {str(exc)}")

    from database import SessionLocal
    fresh_db = SessionLocal()
    try:
        record_audit(
            db=fresh_db,
            module="BACKUPS",
            action="BACKUP_RESTORED_UPLOAD",
            summary=f"Base de datos restaurada desde archivo subido '{file.filename}' (Pre-respaldo: {res['pre_restore_backup']})",
            request=request,
            actor=admin_user,
            entity_type="BackupSQL",
            entity_id=file.filename,
            after_data=res,
            severity="CRITICAL",
            also_activity_log=True,
            activity_type="security",
            commit=True,
        )
    finally:
        fresh_db.close()

    return {
        "success": True,
        "message": f"Base de datos restaurada exitosamente desde '{file.filename}'. Se creó copia preventiva '{res['pre_restore_backup']}'.",
        **res,
    }


@router.delete("/{filename}")
def delete_saved_backup(
    filename: str,
    request: Request,
    admin_user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Elimina un archivo .sql del almacenamiento del servidor."""
    try:
        target = resolve_backup_file(filename)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except FileNotFoundError as fnf:
        raise HTTPException(status_code=404, detail=str(fnf))

    size_deleted = target.stat().st_size
    target.unlink()

    record_audit(
        db=db,
        module="BACKUPS",
        action="BACKUP_DELETED",
        summary=f"Respaldo SQL eliminado del servidor: {filename}",
        request=request,
        actor=admin_user,
        entity_type="BackupSQL",
        entity_id=filename,
        before_data={"filename": filename, "size_bytes": size_deleted},
        severity="WARNING",
        commit=True,
    )
    return {"success": True, "message": f"Respaldo '{filename}' eliminado correctamente."}
