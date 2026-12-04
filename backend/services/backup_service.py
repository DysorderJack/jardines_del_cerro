import datetime
import hashlib
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from sqlalchemy import text
from sqlalchemy.orm import Session

from config import BASE_DIR
from database import engine


BACKUP_DIR = BASE_DIR / "backups"
BACKUP_DIR.mkdir(parents=True, exist_ok=True)


def get_rd_now() -> datetime.datetime:
    return datetime.datetime.utcnow() - datetime.timedelta(hours=4)


def get_sqlite_db_path() -> Optional[str]:
    """Obtiene la ruta física del archivo SQLite configurado en SQLAlchemy."""
    if engine.dialect.name != "sqlite":
        return None
    db_path = engine.url.database
    if not db_path or db_path == ":memory:":
        return None
    return str(Path(db_path).resolve())


def get_database_tables_summary(db: Session) -> Dict[str, Any]:
    """Cuenta las tablas y registros actuales en la base de datos."""
    tables_info: List[Dict[str, Any]] = []
    total_rows = 0

    if engine.dialect.name == "sqlite":
        rows = db.execute(text(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )).fetchall()
        table_names = [r[0] for r in rows]
    else:
        from database import Base
        table_names = sorted(Base.metadata.tables.keys())

    for tbl in table_names:
        try:
            count_res = db.execute(text(f'SELECT COUNT(*) FROM "{tbl}"')).scalar() or 0
        except Exception:
            count_res = 0
        tables_info.append({"table": tbl, "rows": int(count_res)})
        total_rows += int(count_res)

    db_path = get_sqlite_db_path()
    db_size_bytes = os.path.getsize(db_path) if db_path and os.path.exists(db_path) else 0

    return {
        "engine": engine.dialect.name,
        "database_file": os.path.basename(db_path) if db_path else "Remota / PostgreSQL",
        "size_bytes": db_size_bytes,
        "total_tables": len(tables_info),
        "total_rows": total_rows,
        "tables": tables_info,
    }


def generate_sql_dump(db: Session, actor_email: str = "admin@jardinesdelcerro.do", note: str = "") -> Tuple[str, Dict[str, Any]]:
    """
    Genera un volcado SQL completo (.sql) con estructura DDL (CREATE TABLE) y datos (INSERT INTO).
    """
    now_rd = get_rd_now()
    summary = get_database_tables_summary(db)
    db_path = get_sqlite_db_path()

    header_lines = [
        "-- =============================================================================",
        "-- RESPALDO OFICIAL DE BASE DE DATOS (.SQL)",
        "-- Sistema: Torre Residencial Jardines del Cerro IV · Mao, Valverde, R.D.",
        "-- Asignatura: UTESA INF-424 Diseño de Sistemas",
        f"-- Fecha y Hora (RD): {now_rd.strftime('%d/%m/%Y %I:%M:%S %p')}",
        f"-- Generado por: {actor_email}",
        f"-- Motor: {summary['engine'].upper()} | Tablas: {summary['total_tables']} | Registros: {summary['total_rows']}",
    ]
    if note:
        safe_note = note.replace("\n", " ").replace("\r", " ").strip()
        header_lines.append(f"-- Nota / Motivo: {safe_note}")
    header_lines.append("-- =============================================================================")
    header_lines.append("")

    if db_path and os.path.exists(db_path):
        # Asegurar que cualquier cambio pendiente en SQLAlchemy esté volcado antes de leer SQLite
        db.flush()
        conn = sqlite3.connect(db_path, timeout=15)
        try:
            conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except Exception:
            pass
        dump_lines = list(conn.iterdump())
        conn.close()
        sql_body = "\n".join(dump_lines)
    else:
        # Fallback genérico para otros motores SQLAlchemy
        from database import Base
        lines = ["BEGIN TRANSACTION;"]
        for tbl_name, table_obj in Base.metadata.tables.items():
            cols = [c.name for c in table_obj.columns]
            rows = db.execute(table_obj.select()).fetchall()
            for r in rows:
                vals = []
                for v in r:
                    if v is None:
                        vals.append("NULL")
                    elif isinstance(v, bool):
                        vals.append("1" if v else "0")
                    elif isinstance(v, (int, float)):
                        vals.append(str(v))
                    else:
                        escaped = str(v).replace("'", "''")
                        vals.append(f"'{escaped}'")
                col_list = ", ".join(f'"{c}"' for c in cols)
                val_list = ", ".join(vals)
                lines.append(f'INSERT INTO "{tbl_name}" ({col_list}) VALUES ({val_list});')
        lines.append("COMMIT;")
        sql_body = "\n".join(lines)

    full_sql = "\n".join(header_lines) + sql_body + "\n"
    sha256_hex = hashlib.sha256(full_sql.encode("utf-8")).hexdigest()

    meta = {
        "generated_at_rd": now_rd.strftime("%d/%m/%Y %I:%M:%S %p"),
        "tables_count": summary["total_tables"],
        "rows_count": summary["total_rows"],
        "size_bytes": len(full_sql.encode("utf-8")),
        "sha256": sha256_hex,
    }
    return full_sql, meta


def save_sql_backup_file(
    db: Session,
    actor_email: str = "admin@jardinesdelcerro.do",
    label: str = "manual",
    note: str = "",
) -> Dict[str, Any]:
    """Genera y guarda un archivo .sql de respaldo en `backend/backups/`."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    now_rd = get_rd_now()
    safe_label = "".join(c if c.isalnum() or c in "-_" else "_" for c in (label or "manual")).strip("_") or "manual"
    filename = f"backup_jardines_{safe_label}_{now_rd.strftime('%Y%m%d_%H%M%S')}.sql"
    target = BACKUP_DIR / filename

    sql_content, meta = generate_sql_dump(db, actor_email=actor_email, note=note)
    target.write_text(sql_content, encoding="utf-8")

    return {
        "filename": filename,
        "path": str(target),
        "created_at_rd": meta["generated_at_rd"],
        "size_bytes": meta["size_bytes"],
        "tables_count": meta["tables_count"],
        "rows_count": meta["rows_count"],
        "sha256": meta["sha256"],
        "created_by": actor_email,
    }


def list_saved_backups() -> List[Dict[str, Any]]:
    """Lista los archivos .sql guardados en `backend/backups/` ordenados del más reciente al más antiguo."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(
        [p for p in BACKUP_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".sql"],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    results = []
    for f in files:
        stat = f.stat()
        mtime_rd = datetime.datetime.utcfromtimestamp(stat.st_mtime) - datetime.timedelta(hours=4)
        content_bytes = f.read_bytes()
        sha = hashlib.sha256(content_bytes).hexdigest()

        # Extraer metadatos del encabezado si existen
        head_text = content_bytes[:1500].decode("utf-8", errors="ignore")
        created_by = "Administración"
        tables_count = None
        rows_count = None
        for line in head_text.splitlines():
            if line.startswith("-- Generado por:"):
                created_by = line.split(":", 1)[1].strip()
            elif line.startswith("-- Motor:") and "Tablas:" in line:
                try:
                    parts = [p.strip() for p in line.split("|")]
                    for p in parts:
                        if p.startswith("Tablas:"):
                            tables_count = int(p.split(":", 1)[1].strip())
                        elif p.startswith("Registros:"):
                            rows_count = int(p.split(":", 1)[1].strip())
                except Exception:
                    pass

        results.append({
            "filename": f.name,
            "size_bytes": stat.st_size,
            "created_at_rd": mtime_rd.strftime("%d/%m/%Y %I:%M:%S %p"),
            "created_by": created_by,
            "tables_count": tables_count,
            "rows_count": rows_count,
            "sha256": sha,
        })
    return results


def resolve_backup_file(filename: str) -> Path:
    """Resuelve de forma segura un nombre de archivo dentro de `backend/backups/` evitando path traversal."""
    clean_name = os.path.basename((filename or "").strip())
    if not clean_name or not clean_name.lower().endswith(".sql"):
        raise ValueError("Nombre de archivo de respaldo inválido (debe terminar en .sql).")
    target = (BACKUP_DIR / clean_name).resolve()
    if target.parent != BACKUP_DIR.resolve() or not target.exists():
        raise FileNotFoundError(f"El archivo de respaldo '{clean_name}' no existe.")
    return target


def restore_from_sql_content(db: Session, sql_content: str, actor_email: str = "admin@jardinesdelcerro.do") -> Dict[str, Any]:
    """
    Restaura la base de datos SQLite desde un archivo .sql de forma atómica:
    1. Valida y ejecuta el .sql en una base SQLite temporal de pruebas (staging).
    2. Verifica que existan tablas esenciales (`users`, `units`).
    3. Crea un respaldo automático previo de seguridad (`pre_restore`).
    4. Transfiere la base validada usando sqlite3.Connection.backup().
    """
    db_path = get_sqlite_db_path()
    if not db_path:
        raise RuntimeError("La restauración directa de .sql en caliente está disponible para SQLite local/Cloud Run.")

    if not sql_content or ("CREATE TABLE" not in sql_content.upper() and "INSERT INTO" not in sql_content.upper()):
        raise ValueError("El archivo .sql no contiene sentencias SQL válidas (CREATE TABLE / INSERT INTO).")

    # 1. Validar en archivo temporal staging antes de tocar producción
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".db", prefix="jdc_restore_staging_")
    os.close(tmp_fd)

    try:
        staging_conn = sqlite3.connect(tmp_path)
        try:
            staging_conn.executescript(sql_content)
            staging_conn.commit()
            cur = staging_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
            restored_tables = [r[0] for r in cur.fetchall()]
            if "users" not in restored_tables or "units" not in restored_tables:
                raise ValueError(
                    "El respaldo .sql no contiene las tablas esenciales del sistema ('users' y 'units')."
                )
        finally:
            staging_conn.close()

        # 2. Guardar snapshot previo automático para seguridad ante errores
        pre_backup = save_sql_backup_file(
            db=db,
            actor_email=actor_email,
            label="pre_restore",
            note="Respaldo automático previo a restauración .sql"
        )

        # 3. Cerrar sesiones activas de SQLAlchemy y aplicar copia atómica SQLite
        db.close()
        engine.dispose()

        src_conn = sqlite3.connect(tmp_path)
        dst_conn = sqlite3.connect(db_path, timeout=20)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
            src_conn.close()

        return {
            "success": True,
            "restored_tables": restored_tables,
            "restored_tables_count": len(restored_tables),
            "pre_restore_backup": pre_backup["filename"],
        }
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
