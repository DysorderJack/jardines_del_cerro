import os
import json
import shutil
import re
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Request
from sqlalchemy.orm import Session
from database import get_db
from models import User, Unit, RegistrationRequest, ActivityLog, TwoFactorChallenge
from schemas import (
    LoginRequest, UserResponse, UserProfileUpdate, ChangePasswordRequest,
    TwoFactorVerifyLoginRequest, TwoFactorResendRequest,
    TwoFactorSetupRequest, TwoFactorEnableRequest, TwoFactorDisableRequest
)
from config import UPLOAD_DIR
from services.security_service import create_access_token, require_authenticated_user
from services.audit_service import record_audit
from services.two_factor_service import (
    generate_totp_secret, build_otpauth_uri, generate_qr_data_uri,
    verify_totp_code, generate_email_otp, hash_code,
    generate_backup_codes, verify_and_consume_backup_code,
    create_2fa_challenge
)
from services.email_service import send_2fa_code_email

router = APIRouter(prefix="/api/auth", tags=["Autenticación & Registro"])

def serialize_user(u: User) -> dict:
    is_super = (u.role == "superadmin" or (u.email and u.email.lower() == "admin@jardinesdelcerro.do"))
    return {
        "id": u.id,
        "name": u.name,
        "document_id": u.document_id,
        "email": u.email,
        "phone": u.phone or "",
        "role": "superadmin" if is_super else u.role,
        "role_label": "Super Administrador (Desarrollador)" if is_super else u.role_label,
        "unit": u.unit or "",
        "aliquot": u.aliquot or "0.00%",
        "status": u.status,
        "avatar": u.avatar or "US",
        "avatar_url": u.avatar_url,
        "emergency_contact": u.emergency_contact or "",
        "emergency_phone": u.emergency_phone or "",
        "vehicle_plate": u.vehicle_plate or "",
        "vehicle_model": u.vehicle_model or "",
        "official_title": u.official_title or "",
        "notify_email": u.notify_email if u.notify_email is not None else True,
        "notify_whatsapp": u.notify_whatsapp if u.notify_whatsapp is not None else True,
        "subscription_exempt": bool(u.subscription_exempt) or is_super,
        "is_superadmin": is_super,
        "two_factor_enabled": bool(getattr(u, "two_factor_enabled", False)),
        "two_factor_method": getattr(u, "two_factor_method", None) or "totp",
    }


def _mask_email(email: str) -> str:
    if not email or "@" not in email:
        return email or ""
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        return f"{local[0]}***@{domain}"
    return f"{local[:2]}***{local[-1]}@{domain}"


def ensure_default_admin_record(db: Session, email_target: str) -> User:
    """Asegura que las cuentas maestras de administración existan en BD para persistir perfil y 2FA."""
    low = email_target.strip().lower()
    if low in ["admin", "admin@jardinesdelcerro.do", "034-0000001-0", "usr-superadmin", "usr-admin"]:
        u = db.query(User).filter(
            (User.email.ilike("admin@jardinesdelcerro.do")) | (User.id == "usr-admin")
        ).first()
        if not u:
            u = User(
                id="usr-admin",
                document_id="034-0000001-0",
                name="Super Administrador (Desarrollador)",
                email="admin@jardinesdelcerro.do",
                phone="(809) 555-0100",
                role="superadmin",
                role_label="Super Administrador (Desarrollador)",
                unit="Admin",
                aliquot="100.0%",
                password_hash="admin123",
                status="approved",
                avatar="SA",
                subscription_exempt=True
            )
            db.add(u)
            db.commit()
            db.refresh(u)
        return u

    if low in ["gerencia@jardinesdelcerro.do", "usr-admin-gerencia", "usr-admin-regular", "034-0009999-1"]:
        u = db.query(User).filter(User.email.ilike("gerencia@jardinesdelcerro.do")).first()
        if not u:
            u = User(
                id="usr-admin-gerencia",
                document_id="034-0009999-1",
                name="Lic. Fernando Morales (Gerencia)",
                email="gerencia@jardinesdelcerro.do",
                phone="(809) 555-0188",
                role="admin",
                role_label="Administrador Condominal Regular",
                unit="Admin",
                aliquot="0.00%",
                password_hash="admin123",
                status="approved",
                avatar="FM",
                subscription_exempt=False
            )
            db.add(u)
            db.commit()
            db.refresh(u)
        return u
    return None


def _complete_login_response(user: User, db: Session, request: Request, via_2fa: bool = False) -> dict:
    user_dict = serialize_user(user)
    token = create_access_token(user_dict)
    action_name = "2FA_LOGIN_OK" if via_2fa else "LOGIN_OK"
    summary_msg = (
        f"Inicio de sesión con 2FA ({user.two_factor_method or 'totp'}) exitoso para {user.name} ({user_dict['role']})"
        if via_2fa
        else f"Inicio de sesión exitoso para {user.name} ({user_dict['role']})"
    )
    record_audit(
        db=db,
        module="AUTH",
        action=action_name,
        summary=summary_msg,
        request=request,
        actor=user_dict,
        entity_type="User",
        entity_id=user.id,
        severity="INFO",
        commit=True,
    )
    return {
        "success": True,
        "token": token,
        "user": user_dict
    }


def _issue_login_or_2fa_challenge(user: User, db: Session, request: Request) -> dict:
    """Si el usuario tiene 2FA activo emite reto 2FA; si no, inicia sesión directamente."""
    if getattr(user, "two_factor_enabled", False):
        method = (getattr(user, "two_factor_method", None) or "totp").lower()
        plain_otp = None
        email_sent = None
        email_error = None

        if method == "email":
            plain_otp = generate_email_otp()
            email_res = send_2fa_code_email(
                recipient_name=user.name,
                recipient_email=user.email,
                otp_code=plain_otp,
                purpose="login"
            )
            email_sent = bool(email_res.get("sent_real_smtp"))
            email_error = email_res.get("error")

        challenge = create_2fa_challenge(
            db=db,
            user=user,
            method=method,
            plain_email_code=plain_otp,
            ttl_minutes=5,
        )
        record_audit(
            db=db,
            module="2FA",
            action="2FA_CHALLENGE",
            summary=f"Reto 2FA ({method.upper()}) requerido para {user.name} ({user.email})",
            request=request,
            actor=serialize_user(user),
            entity_type="TwoFactorChallenge",
            entity_id=challenge.id,
            severity="INFO",
            commit=True,
        )
        return {
            "success": True,
            "requires_2fa": True,
            "challenge_token": challenge.id,
            "two_factor_method": method,
            "masked_email": _mask_email(user.email),
            "email_sent": email_sent,
            "email_error": email_error,
            "expires_in_seconds": 300,
            "user_preview": {
                "name": user.name,
                "role": user.role,
                "role_label": user.role_label,
            }
        }

    return _complete_login_response(user, db, request, via_2fa=False)


@router.post("/login")
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """
    Inicio de sesión para Administrador o Residente (Propietario / Inquilino).
    Soporta Verificación en Dos Pasos (2FA) opcional por TOTP o Correo.
    """
    doc = payload.document_id.strip()

    # 1. Super Administrador (Desarrollador / Programador)
    if doc.lower() in ["admin", "admin@jardinesdelcerro.do", "034-0000001-0"]:
        admin_user = ensure_default_admin_record(db, "admin@jardinesdelcerro.do")
        valid_passwords = ["admin123", "1234"]
        if admin_user and admin_user.password_hash:
            valid_passwords.append(admin_user.password_hash)
        if payload.password in valid_passwords:
            return _issue_login_or_2fa_challenge(admin_user, db, request)
        record_audit(
            db=db,
            module="AUTH",
            action="LOGIN_FAILED",
            summary=f"Intento fallido de inicio de sesión administrativo para '{doc}'",
            request=request,
            actor={"name": doc, "email": "admin@jardinesdelcerro.do", "role": "superadmin"},
            severity="WARNING",
            commit=True,
        )
        raise HTTPException(status_code=401, detail="Contraseña incorrecta de administrador.")

    # 2. Administrador Regular Demo (Requiere Suscripción SaaS)
    if doc.lower() == "gerencia@jardinesdelcerro.do":
        ger_user = ensure_default_admin_record(db, "gerencia@jardinesdelcerro.do")
        valid_pw = [ger_user.password_hash or "admin123", "admin123"]
        if payload.password in valid_pw:
            return _issue_login_or_2fa_challenge(ger_user, db, request)
        record_audit(
            db=db,
            module="AUTH",
            action="LOGIN_FAILED",
            summary=f"Contraseña incorrecta para cuenta de gerencia '{doc}'",
            request=request,
            actor={"name": doc, "email": "gerencia@jardinesdelcerro.do", "role": "admin"},
            severity="WARNING",
            commit=True,
        )
        raise HTTPException(status_code=401, detail="Contraseña incorrecta de administrador.")

    # 3. Búsqueda de usuario (Residente u otro Admin) en base de datos
    doc_digits = re.sub(r"\D", "", doc)
    user = db.query(User).filter(
        (User.document_id == doc) | (User.email.ilike(doc))
    ).first()

    if not user and doc_digits:
        for u in db.query(User).all():
            if u.document_id and re.sub(r"\D", "", u.document_id) == doc_digits:
                user = u
                break

    if not user:
        record_audit(
            db=db,
            module="AUTH",
            action="LOGIN_FAILED",
            summary=f"Intento de inicio de sesión con identificador inexistente: '{doc}'",
            request=request,
            severity="WARNING",
            commit=True,
        )
        raise HTTPException(status_code=404, detail="Usuario o cédula no encontrada en el padrón.")

    if user.password_hash and user.password_hash != payload.password:
        record_audit(
            db=db,
            module="AUTH",
            action="LOGIN_FAILED",
            summary=f"Contraseña incorrecta para usuario {user.name} ({user.email})",
            request=request,
            actor=serialize_user(user),
            entity_type="User",
            entity_id=user.id,
            severity="WARNING",
            commit=True,
        )
        raise HTTPException(status_code=401, detail="Contraseña incorrecta.")

    if user.status != "approved":
        record_audit(
            db=db,
            module="AUTH",
            action="LOGIN_BLOCKED",
            summary=f"Acceso bloqueado por estado '{user.status}' para {user.name} ({user.email})",
            request=request,
            actor=serialize_user(user),
            entity_type="User",
            entity_id=user.id,
            severity="WARNING",
            commit=True,
        )
        raise HTTPException(
            status_code=403,
            detail=f"Tu cuenta se encuentra en estado '{user.status}'. Esperando aprobación de contrato por administración."
        )

    return _issue_login_or_2fa_challenge(user, db, request)

@router.post("/register")
async def register(
    request: Request,
    full_name: str = Form(...),
    document_id: str = Form(...),
    email: str = Form(...),
    phone: str = Form(...),
    unit: str = Form(...),
    role: str = Form(...), # 'owner' o 'tenant'
    password: Optional[str] = Form(None),
    contract_file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db)
):
    """
    Registro formal de Propietario o Inquilino con validaciones estrictas:
    1. Cédula y correo no duplicados (en padrón activo y solicitudes pendientes).
    2. Documento físico de contrato notariado obligatorio (PDF o Imagen).
    3. Contraseña segura (mínimo 8 caracteres, mayúscula, minúscula, número y símbolo).
    Cumple con el Punto 16.3 y 16.4 del Diseño de Sistemas.
    """
    clean_doc = document_id.strip()
    clean_email = email.strip().lower()

    # 1. Validación de unicidad de Cédula y Correo en usuarios registrados
    existing_user = db.query(User).filter(
        (User.document_id.ilike(clean_doc)) | (User.email.ilike(clean_email))
    ).first()
    if existing_user:
        if existing_user.document_id.lower() == clean_doc.lower():
            raise HTTPException(
                status_code=400,
                detail=f"La cédula o identificación '{clean_doc}' ya se encuentra registrada en el padrón del condominio."
            )
        else:
            raise HTTPException(
                status_code=400,
                detail=f"El correo electrónico '{clean_email}' ya se encuentra registrado en el sistema."
            )

    # 2. Validación de Cédula y Correo en solicitudes pendientes
    existing_req = db.query(RegistrationRequest).filter(
        ((RegistrationRequest.document_id.ilike(clean_doc)) | (RegistrationRequest.email.ilike(clean_email))) &
        (RegistrationRequest.status == "pending")
    ).first()
    if existing_req:
        if existing_req.document_id.lower() == clean_doc.lower():
            raise HTTPException(
                status_code=400,
                detail=f"Ya existe una solicitud pendiente de aprobación (ID: {existing_req.id}) para la cédula '{clean_doc}'."
            )
        else:
            raise HTTPException(
                status_code=400,
                detail=f"Ya existe una solicitud pendiente de aprobación para el correo '{clean_email}'."
            )

    # 2.5 Validación: Unidad disponible (no ocupada por un residente aprobado)
    clean_unit = unit.replace("Unidad", "").replace("unidad", "").strip()
    occupied_resident = db.query(User).filter(
        ((User.unit == unit) | (User.unit == clean_unit)) &
        (User.status == "approved")
    ).first()
    if occupied_resident:
        raise HTTPException(
            status_code=400,
            detail=f"La Unidad {unit} ya se encuentra ocupada por un residente activo. Por favor selecciona una unidad disponible."
        )

    occupied_unit = db.query(Unit).filter(
        ((Unit.number == unit) | (Unit.number == clean_unit)) &
        (Unit.status == "occupied")
    ).first()
    if occupied_unit:
        raise HTTPException(
            status_code=400,
            detail=f"La Unidad {unit} ya se encuentra ocupada en el sistema. Por favor selecciona una unidad disponible."
        )

    # 3. Validación obligatoria de subida física de contrato
    if not contract_file or not contract_file.filename or len(contract_file.filename.strip()) == 0:
        raise HTTPException(
            status_code=400,
            detail="Es obligatorio adjuntar el archivo físico del contrato notariado (PDF o Imagen)."
        )

    allowed_exts = {".pdf", ".jpg", ".jpeg", ".png", ".webp"}
    ext = os.path.splitext(contract_file.filename)[1].lower()
    if ext not in allowed_exts:
        raise HTTPException(
            status_code=400,
            detail=f"Formato de archivo inválido ('{ext}'). Solo se aceptan documentos en formato PDF, JPG, PNG o WEBP."
        )

    # 4. Validación de contraseña segura
    clean_pass = (password or "").strip()
    if not clean_pass:
        raise HTTPException(
            status_code=400,
            detail="Debes especificar una contraseña segura para tu cuenta."
        )

    if len(clean_pass) < 8:
        raise HTTPException(
            status_code=400,
            detail="La contraseña debe tener al menos 8 caracteres."
        )

    if not re.search(r"[A-Z]", clean_pass):
        raise HTTPException(
            status_code=400,
            detail="La contraseña debe contener al menos una letra mayúscula (A-Z)."
        )

    if not re.search(r"[a-z]", clean_pass):
        raise HTTPException(
            status_code=400,
            detail="La contraseña debe contener al menos una letra minúscula (a-z)."
        )

    if not re.search(r"\d", clean_pass):
        raise HTTPException(
            status_code=400,
            detail="La contraseña debe contener al menos un número (0-9)."
        )

    if not re.search(r"[!@#$%^&*()_+\-=\[\]{};':\"\\|,.<>\/?~`]", clean_pass):
        raise HTTPException(
            status_code=400,
            detail="La contraseña debe contener al menos un carácter especial (!, @, #, $, %, &, *, etc.)."
        )

    # Guardar archivo físico en el servidor
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = f"Contrato_{clean_doc.replace('-', '')}_{timestamp}{ext}"
    dest_path = UPLOAD_DIR / safe_name
    with open(dest_path, "wb") as buffer:
        shutil.copyfileobj(contract_file.file, buffer)
    saved_filename = safe_name

    role_label = "Propietario Adquirente" if role == "owner" else "Inquilino Arrendatario"
    aliquot = "4.65%" if role == "owner" else "0.00%"
    initials = "".join([n[0] for n in full_name.split()[:2]]).upper() or "US"

    # 1. Crear solicitud para auditoría del administrador
    req_id = f"SOL-2026-{int(datetime.now().timestamp()) % 1000:03d}"
    new_request = RegistrationRequest(
        id=req_id,
        applicant_name=full_name,
        document_id=clean_doc,
        email=clean_email,
        phone=phone,
        unit=unit,
        role_requested=role,
        role_label=role_label,
        contract_filename=saved_filename,
        contract_date=datetime.now().strftime("%d %b %Y"),
        status="pending",
        notes=f"Solicitud radicada en línea con contrato {saved_filename}."
    )
    db.add(new_request)

    # 2. Crear usuario en estado pendiente con la contraseña provista
    new_user = User(
        id=f"usr-{unit.lower()}-{int(datetime.now().timestamp()) % 10000}",
        document_id=clean_doc,
        name=full_name,
        email=clean_email,
        phone=phone,
        role=role,
        role_label=role_label,
        unit=unit,
        aliquot=aliquot,
        password_hash=clean_pass,
        status="pending",
        avatar=initials
    )
    db.add(new_user)

    # 3. Registrar actividad en bitácora
    log = ActivityLog(
        title=f"Nueva solicitud de acceso: {full_name} ({role_label}) para Unidad {unit}",
        time="Hace un momento",
        activity_type="user"
    )
    db.add(log)
    record_audit(
        db=db,
        module="SOLICITUDES",
        action="REGISTER_REQUEST",
        summary=f"Solicitud de registro enviada por {full_name} ({role_label}) para Unidad {unit}",
        request=request,
        actor={"id": new_user.id, "name": full_name, "email": clean_email, "role": role},
        entity_type="RegistrationRequest",
        entity_id=req_id,
        after_data={"unit": unit, "role": role, "contract": saved_filename},
        severity="INFO",
    )

    db.commit()

    return {
        "success": True,
        "message": "Solicitud de acceso enviada correctamente. El administrador auditará el contrato notariado.",
        "request_id": req_id,
        "contract_file": saved_filename
    }

@router.get("/users")
def get_users(db: Session = Depends(get_db)):
    """Retorna el padrón de usuarios registrados con sus datos de perfil."""
    users = db.query(User).all()
    return [serialize_user(u) for u in users]

# =========================================================================
# GESTIÓN DE CUENTA Y PERFIL (ADMINISTRADOR & RESIDENTE)
# =========================================================================

def find_user_by_identifier(db: Session, identifier: str) -> Optional[User]:
    clean_id = (identifier or "").strip()
    if not clean_id:
        return None
    
    # 1. Por ID directo
    u = db.query(User).filter(User.id == clean_id).first()
    if u:
        return u
        
    # 2. Por Email
    u = db.query(User).filter(User.email.ilike(clean_id)).first()
    if u:
        return u
        
    # 3. Por Cédula exacta
    u = db.query(User).filter(User.document_id == clean_id).first()
    if u:
        return u
        
    # 4. Por Cédula normalizada (solo dígitos)
    digits = re.sub(r"\D", "", clean_id)
    if digits:
        for user_item in db.query(User).all():
            if user_item.document_id and re.sub(r"\D", "", user_item.document_id) == digits:
                return user_item
                
    # 5. Manejo especial de cuentas maestras de administración
    if clean_id.lower() in ["admin", "superadmin", "usr-superadmin", "admin@jardinesdelcerro.do", "usr-admin"]:
        return ensure_default_admin_record(db, "admin@jardinesdelcerro.do")

    if clean_id.lower() in ["gerencia@jardinesdelcerro.do", "usr-admin-gerencia", "usr-admin-regular", "034-0009999-1"]:
        return ensure_default_admin_record(db, "gerencia@jardinesdelcerro.do")
            
    return None

@router.get("/profile/{identifier}")
def get_user_profile(identifier: str, db: Session = Depends(get_db)):
    """Obtiene los datos completos de perfil de un residente o administrador."""
    user = find_user_by_identifier(db, identifier)
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado en el sistema.")
    return {"success": True, "user": serialize_user(user)}

@router.put("/profile/{identifier}")
def update_user_profile(identifier: str, payload: UserProfileUpdate, request: Request, db: Session = Depends(get_db)):
    """
    Actualiza datos del perfil: correo, teléfono, datos de emergencia, vehículos o título oficial.
    Valida unicidad de correo.
    """
    user = find_user_by_identifier(db, identifier)
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    before_snapshot = {
        "name": user.name,
        "email": user.email,
        "phone": user.phone,
        "vehicle_plate": user.vehicle_plate,
        "official_title": user.official_title,
    }

    # 1. Validación de nuevo correo electrónico
    if payload.email is not None and payload.email.strip():
        new_email = payload.email.strip().lower()
        if not re.match(r"^[^@]+@[^@]+\.[^@]+$", new_email):
            raise HTTPException(status_code=400, detail="Formato de correo electrónico inválido.")
        
        # Verificar unicidad (que ningún otro usuario tenga este correo)
        existing = db.query(User).filter(User.email.ilike(new_email), User.id != user.id).first()
        if existing:
            raise HTTPException(status_code=400, detail="El correo electrónico ya está registrado por otro usuario en el condominio.")
        user.email = new_email

    # 2. Nombre
    if payload.name is not None and payload.name.strip():
        user.name = payload.name.strip()
        if not user.avatar_url:
            parts = user.name.split()
            user.avatar = ("".join([p[0] for p in parts[:2]])).upper() or "US"

    # 3. Teléfono
    if payload.phone is not None:
        user.phone = payload.phone.strip()

    # 4. Avatar URL
    if payload.avatar_url is not None:
        user.avatar_url = payload.avatar_url

    # 5. Contacto de Emergencia
    if payload.emergency_contact is not None:
        user.emergency_contact = payload.emergency_contact.strip()
    if payload.emergency_phone is not None:
        user.emergency_phone = payload.emergency_phone.strip()

    # 6. Placas y Vehículo
    if payload.vehicle_plate is not None:
        user.vehicle_plate = payload.vehicle_plate.strip().upper()
    if payload.vehicle_model is not None:
        user.vehicle_model = payload.vehicle_model.strip()

    # 7. Cargo / Título Oficial (Admin)
    if payload.official_title is not None:
        user.official_title = payload.official_title.strip()

    # 8. Notificaciones
    if payload.notify_email is not None:
        user.notify_email = payload.notify_email
    if payload.notify_whatsapp is not None:
        user.notify_whatsapp = payload.notify_whatsapp

    # Registrar en bitácora de actividad y trazabilidad
    log = ActivityLog(
        title=f"Perfil actualizado: {user.name} ({user.email})",
        activity_type="user"
    )
    db.add(log)
    after_snapshot = {
        "name": user.name,
        "email": user.email,
        "phone": user.phone,
        "vehicle_plate": user.vehicle_plate,
        "official_title": user.official_title,
    }
    record_audit(
        db=db,
        module="PERFIL",
        action="PROFILE_UPDATED",
        summary=f"Perfil actualizado para {user.name} ({user.email})",
        request=request,
        actor=serialize_user(user),
        entity_type="User",
        entity_id=user.id,
        before_data=before_snapshot,
        after_data=after_snapshot,
        severity="INFO",
    )
    db.commit()
    db.refresh(user)

    return {
        "success": True,
        "message": "Información de perfil actualizada exitosamente.",
        "user": serialize_user(user)
    }

@router.put("/change-password/{identifier}")
def change_password(identifier: str, payload: ChangePasswordRequest, request: Request, db: Session = Depends(get_db)):
    """Permite al usuario cambiar su contraseña validando la contraseña actual."""
    user = find_user_by_identifier(db, identifier)
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    # Validar contraseña actual
    current_pass = (payload.current_password or "").strip()
    valid_curr = [user.password_hash or "1234"]
    if user.role in ["admin", "superadmin"] or user.email == "admin@jardinesdelcerro.do":
        valid_curr.extend(["admin123", "1234"])

    if current_pass not in valid_curr:
        record_audit(
            db=db,
            module="AUTH",
            action="PASSWORD_CHANGE_FAILED",
            summary=f"Intento fallido de cambio de contraseña para {user.name}",
            request=request,
            actor=serialize_user(user),
            entity_type="User",
            entity_id=user.id,
            severity="WARNING",
            commit=True,
        )
        raise HTTPException(status_code=400, detail="La contraseña actual ingresada es incorrecta.")

    new_pass = (payload.new_password or "").strip()
    if len(new_pass) < 4:
        raise HTTPException(status_code=400, detail="La nueva contraseña debe tener al menos 4 caracteres.")

    if new_pass == current_pass:
        raise HTTPException(status_code=400, detail="La nueva contraseña no puede ser idéntica a la anterior.")

    user.password_hash = new_pass

    log = ActivityLog(
        title=f"Cambio de contraseña exitoso para {user.name}",
        activity_type="security"
    )
    db.add(log)
    record_audit(
        db=db,
        module="AUTH",
        action="PASSWORD_CHANGED",
        summary=f"Cambio de contraseña completado para {user.name} ({user.email})",
        request=request,
        actor=serialize_user(user),
        entity_type="User",
        entity_id=user.id,
        severity="WARNING",
    )
    db.commit()

    return {
        "success": True,
        "message": "Contraseña actualizada exitosamente."
    }

@router.post("/upload-avatar/{identifier}")
async def upload_avatar(
    identifier: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """Sube y actualiza la foto de perfil del usuario."""
    user = find_user_by_identifier(db, identifier)
    if not user:
        if identifier.lower() in ["admin", "admin@jardinesdelcerro.do", "usr-superadmin"]:
            user = db.query(User).filter(User.role == "admin").first()
            if not user:
                user = User(
                    id="usr-admin",
                    document_id="034-0000001-0",
                    name="Super Administrador (Desarrollador)",
                    email="admin@jardinesdelcerro.do",
                    phone="(809) 555-0100",
                    role="admin",
                    role_label="Super Administrador (Desarrollador)",
                    unit="Admin",
                    aliquot="100.0%",
                    password_hash="admin123",
                    status="approved",
                    avatar="SA",
                    subscription_exempt=True
                )
                db.add(user)
                db.commit()
                db.refresh(user)
        else:
            raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    if not file or not file.filename:
        raise HTTPException(status_code=400, detail="No se recibió ningún archivo de imagen.")

    allowed_exts = {".jpg", ".jpeg", ".png", ".webp"}
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in allowed_exts:
        raise HTTPException(status_code=400, detail="Formato inválido. Solo se admiten imágenes JPG, PNG o WEBP.")

    avatars_dir = UPLOAD_DIR / "avatars"
    avatars_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = f"avatar_{re.sub(r'[^a-zA-Z0-9]', '', user.id)}_{timestamp}{ext}"
    dest_path = avatars_dir / safe_name

    with open(dest_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    user.avatar_url = f"/uploads/avatars/{safe_name}"
    db.commit()
    db.refresh(user)

    return {
        "success": True,
        "avatar_url": user.avatar_url,
        "user": serialize_user(user)
    }

@router.delete("/avatar/{identifier}")
def delete_avatar(identifier: str, db: Session = Depends(get_db)):
    """Elimina la foto personalizada de perfil para volver a usar las iniciales."""
    user = find_user_by_identifier(db, identifier)
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    user.avatar_url = None
    db.commit()
    db.refresh(user)

    return {
        "success": True,
        "message": "Foto de perfil eliminada correctamente.",
        "user": serialize_user(user)
    }


# =========================================================================
# AUTENTICACIÓN EN DOS FACTORES (2FA) - DISPONIBLE PARA TODOS LOS USUARIOS
# =========================================================================

def _authorize_2fa_owner(current_auth: dict, target_user: User):
    caller_id = str(current_auth.get("sub") or "")
    caller_email = str(current_auth.get("email") or "").lower()
    caller_role = str(current_auth.get("role") or "").lower()
    is_same_user = (
        caller_id == str(target_user.id)
        or (caller_email and caller_email == (target_user.email or "").lower())
    )
    if not is_same_user and caller_role != "superadmin":
        raise HTTPException(
            status_code=403,
            detail="No tienes autorización para modificar la seguridad 2FA de otra cuenta."
        )


@router.post("/2fa/verify")
def verify_2fa_login(payload: TwoFactorVerifyLoginRequest, request: Request, db: Session = Depends(get_db)):
    """
    Paso 2 del inicio de sesión: valida el código TOTP (App), OTP (Correo) o Código de Respaldo.
    """
    challenge = db.query(TwoFactorChallenge).filter(TwoFactorChallenge.id == payload.challenge_token).first()
    if not challenge:
        raise HTTPException(status_code=404, detail="Sesión de verificación 2FA inválida o inexistente.")

    if challenge.used:
        raise HTTPException(status_code=400, detail="Este código de verificación ya fue utilizado. Inicia sesión nuevamente.")

    if datetime.utcnow() > challenge.expires_at:
        challenge.used = True
        db.commit()
        raise HTTPException(status_code=401, detail="El reto de verificación 2FA ha expirado. Inicia sesión nuevamente.")

    if challenge.attempts >= challenge.max_attempts:
        challenge.used = True
        db.commit()
        raise HTTPException(status_code=429, detail="Demasiados intentos fallidos. Inicia sesión nuevamente por seguridad.")

    user = db.query(User).filter(User.id == challenge.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario asociado no encontrado.")

    code_clean = (payload.code or "").strip()
    is_valid = False
    used_backup = False

    if payload.is_backup_code or code_clean.upper().startswith("JDC-"):
        is_valid = verify_and_consume_backup_code(db, user, code_clean)
        used_backup = is_valid
    elif challenge.method == "email":
        is_valid = bool(challenge.email_code_hash and hash_code(code_clean) == challenge.email_code_hash)
    else:
        is_valid = verify_totp_code(user.two_factor_secret or "", code_clean)

    if not is_valid:
        challenge.attempts += 1
        remaining = max(0, challenge.max_attempts - challenge.attempts)
        record_audit(
            db=db,
            module="2FA",
            action="2FA_VERIFY_FAILED",
            summary=f"Código 2FA inválido para {user.name} ({user.email}). Intentos restantes: {remaining}",
            request=request,
            actor=serialize_user(user),
            entity_type="User",
            entity_id=user.id,
            severity="WARNING",
        )
        db.commit()
        raise HTTPException(
            status_code=401,
            detail=f"Código 2FA incorrecto. Te quedan {remaining} intento(s)."
        )

    challenge.used = True
    db.commit()

    if used_backup:
        record_audit(
            db=db,
            module="2FA",
            action="2FA_BACKUP_USED",
            summary=f"Código de respaldo 2FA utilizado por {user.name} ({user.email})",
            request=request,
            actor=serialize_user(user),
            entity_type="User",
            entity_id=user.id,
            severity="WARNING",
            commit=True,
        )

    return _complete_login_response(user, db, request, via_2fa=True)


@router.post("/2fa/resend-email")
def resend_2fa_email(payload: TwoFactorResendRequest, request: Request, db: Session = Depends(get_db)):
    """Reenvía un nuevo código OTP por correo electrónico durante un reto 2FA activo."""
    challenge = db.query(TwoFactorChallenge).filter(TwoFactorChallenge.id == payload.challenge_token).first()
    if not challenge or challenge.used or datetime.utcnow() > challenge.expires_at:
        raise HTTPException(status_code=400, detail="El reto 2FA no está activo o ha expirado.")

    if challenge.method != "email":
        raise HTTPException(status_code=400, detail="Este reto corresponde a App Autenticadora (TOTP), no a correo.")

    user = db.query(User).filter(User.id == challenge.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    new_otp = generate_email_otp()
    challenge.email_code_hash = hash_code(new_otp)
    challenge.attempts = 0
    db.commit()

    email_res = send_2fa_code_email(
        recipient_name=user.name,
        recipient_email=user.email,
        otp_code=new_otp,
        purpose="login"
    )
    record_audit(
        db=db,
        module="2FA",
        action="2FA_EMAIL_RESENT",
        summary=f"Código 2FA reenviado al correo de {user.name} ({_mask_email(user.email)})",
        request=request,
        actor=serialize_user(user),
        entity_type="User",
        entity_id=user.id,
        severity="INFO",
        commit=True,
    )
    return {
        "success": True,
        "masked_email": _mask_email(user.email),
        "email_sent": bool(email_res.get("sent_real_smtp")),
        "email_error": email_res.get("error"),
        "message": "Se generó un nuevo código temporal de verificación."
    }


@router.get("/2fa/status/{identifier}")
def get_2fa_status(
    identifier: str,
    current_auth: dict = Depends(require_authenticated_user),
    db: Session = Depends(get_db)
):
    """Consulta el estado actual de 2FA y códigos de respaldo restantes del usuario."""
    user = find_user_by_identifier(db, identifier)
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    _authorize_2fa_owner(current_auth, user)

    backup_remaining = 0
    if user.two_factor_backup_codes:
        try:
            backup_remaining = len(json.loads(user.two_factor_backup_codes))
        except Exception:
            backup_remaining = 0

    return {
        "success": True,
        "two_factor_enabled": bool(user.two_factor_enabled),
        "two_factor_method": user.two_factor_method or "totp",
        "backup_codes_remaining": backup_remaining,
        "confirmed_at": user.two_factor_confirmed_at.isoformat() if user.two_factor_confirmed_at else None,
        "email": user.email,
    }


@router.post("/2fa/setup/{identifier}")
def setup_2fa(
    identifier: str,
    payload: TwoFactorSetupRequest,
    request: Request,
    current_auth: dict = Depends(require_authenticated_user),
    db: Session = Depends(get_db)
):
    """
    Prepara la configuración de 2FA sin activarlo todavía:
    - 'totp': genera secreto Base32 y código QR PNG en Base64.
    - 'email': envía código de prueba de 6 dígitos al correo del usuario.
    """
    user = find_user_by_identifier(db, identifier)
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    _authorize_2fa_owner(current_auth, user)

    method = (payload.method or "totp").strip().lower()
    if method not in ("totp", "email"):
        raise HTTPException(status_code=400, detail="Método 2FA no soportado. Usa 'totp' o 'email'.")

    if method == "totp":
        secret = generate_totp_secret()
        otpauth_uri = build_otpauth_uri(user.email, secret)
        qr_data_uri = generate_qr_data_uri(otpauth_uri)
        return {
            "success": True,
            "method": "totp",
            "secret": secret,
            "otpauth_uri": otpauth_uri,
            "qr_data_uri": qr_data_uri,
            "message": "Escanea el código QR con Google Authenticator o Authy e ingresa el código de 6 dígitos para confirmar."
        }

    # Método Email OTP
    otp = generate_email_otp()
    email_res = send_2fa_code_email(
        recipient_name=user.name,
        recipient_email=user.email,
        otp_code=otp,
        purpose="setup"
    )
    challenge = create_2fa_challenge(
        db=db,
        user=user,
        method="setup_email",
        plain_email_code=otp,
        ttl_minutes=10,
    )
    return {
        "success": True,
        "method": "email",
        "challenge_token": challenge.id,
        "masked_email": _mask_email(user.email),
        "email_sent": bool(email_res.get("sent_real_smtp")),
        "email_error": email_res.get("error"),
        "message": (
            f"Código enviado a {_mask_email(user.email)}."
            if email_res.get("sent_real_smtp")
            else "El servidor no tiene proveedor SMTP/Brevo configurado en este entorno. Si no recibes el correo, te recomendamos usar App Autenticadora (QR)."
        )
    }


@router.post("/2fa/enable/{identifier}")
def enable_2fa(
    identifier: str,
    payload: TwoFactorEnableRequest,
    request: Request,
    current_auth: dict = Depends(require_authenticated_user),
    db: Session = Depends(get_db)
):
    """Confirma el código de verificación y activa el 2FA en la cuenta del usuario."""
    user = find_user_by_identifier(db, identifier)
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    _authorize_2fa_owner(current_auth, user)

    method = (payload.method or "totp").strip().lower()
    code_clean = (payload.code or "").strip()

    if method == "totp":
        if not payload.secret or not verify_totp_code(payload.secret, code_clean):
            raise HTTPException(status_code=400, detail="El código de 6 dígitos de la app autenticadora es incorrecto o expiró.")
        user.two_factor_secret = payload.secret
    elif method == "email":
        challenge = db.query(TwoFactorChallenge).filter(
            TwoFactorChallenge.user_id == user.id,
            TwoFactorChallenge.method == "setup_email",
            TwoFactorChallenge.used == False
        ).order_by(TwoFactorChallenge.created_at.desc()).first()
        if not challenge or datetime.utcnow() > challenge.expires_at:
            raise HTTPException(status_code=400, detail="El código de confirmación por correo expiró. Solicita uno nuevo.")
        if not challenge.email_code_hash or hash_code(code_clean) != challenge.email_code_hash:
            challenge.attempts += 1
            db.commit()
            raise HTTPException(status_code=400, detail="El código ingresado no coincide con el enviado a tu correo.")
        challenge.used = True
    else:
        raise HTTPException(status_code=400, detail="Método 2FA inválido.")

    plain_backups, hashed_backups = generate_backup_codes(6)
    user.two_factor_enabled = True
    user.two_factor_method = method
    user.two_factor_backup_codes = hashed_backups
    user.two_factor_confirmed_at = datetime.utcnow()

    db.add(ActivityLog(
        title=f"2FA ({method.upper()}) activado para {user.name}",
        time="Hace un momento",
        activity_type="security"
    ))
    record_audit(
        db=db,
        module="2FA",
        action="2FA_ENABLED",
        summary=f"Autenticación en Dos Factores ({method.upper()}) activada por {user.name} ({user.role})",
        request=request,
        actor=serialize_user(user),
        entity_type="User",
        entity_id=user.id,
        after_data={"two_factor_enabled": True, "method": method},
        severity="CRITICAL",
    )
    db.commit()
    db.refresh(user)

    return {
        "success": True,
        "message": f"Autenticación en Dos Factores ({method.upper()}) activada con éxito.",
        "backup_codes": plain_backups,
        "user": serialize_user(user)
    }


@router.post("/2fa/disable/{identifier}")
def disable_2fa(
    identifier: str,
    payload: TwoFactorDisableRequest,
    request: Request,
    current_auth: dict = Depends(require_authenticated_user),
    db: Session = Depends(get_db)
):
    """Desactiva el 2FA validando la contraseña actual del usuario."""
    user = find_user_by_identifier(db, identifier)
    if not user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    _authorize_2fa_owner(current_auth, user)

    curr_pw = (payload.current_password or "").strip()
    valid_curr = [user.password_hash or "1234"]
    if user.role in ["admin", "superadmin"] or user.email == "admin@jardinesdelcerro.do":
        valid_curr.extend(["admin123", "1234"])
    if curr_pw not in valid_curr:
        raise HTTPException(status_code=401, detail="Contraseña actual incorrecta.")

    if user.two_factor_enabled and user.two_factor_method == "totp" and payload.code:
        code_ok = verify_totp_code(user.two_factor_secret or "", payload.code) or verify_and_consume_backup_code(db, user, payload.code)
        if not code_ok:
            raise HTTPException(status_code=401, detail="Código 2FA inválido para desactivar.")

    prev_method = user.two_factor_method
    user.two_factor_enabled = False
    user.two_factor_secret = None
    user.two_factor_backup_codes = None
    user.two_factor_confirmed_at = None

    db.add(ActivityLog(
        title=f"2FA desactivado para {user.name}",
        time="Hace un momento",
        activity_type="security"
    ))
    record_audit(
        db=db,
        module="2FA",
        action="2FA_DISABLED",
        summary=f"Autenticación en Dos Factores desactivada por {user.name} ({user.role})",
        request=request,
        actor=serialize_user(user),
        entity_type="User",
        entity_id=user.id,
        before_data={"two_factor_enabled": True, "method": prev_method},
        after_data={"two_factor_enabled": False},
        severity="WARNING",
    )
    db.commit()
    db.refresh(user)

    return {
        "success": True,
        "message": "Autenticación en Dos Factores desactivada.",
        "user": serialize_user(user)
    }


