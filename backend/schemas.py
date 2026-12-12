from typing import Optional, List, Dict, Any
from pydantic import BaseModel

# Auth Schemas
class LoginRequest(BaseModel):
    document_id: str
    password: str = "1234"
    role: Optional[str] = None # 'owner', 'tenant', 'admin'

class UserResponse(BaseModel):
    id: str
    name: str
    document_id: str
    email: str
    phone: Optional[str] = None
    role: str
    role_label: str
    unit: Optional[str] = None
    aliquot: Optional[str] = "4.65%"
    status: str
    avatar: str
    avatar_url: Optional[str] = None
    emergency_contact: Optional[str] = None
    emergency_phone: Optional[str] = None
    vehicle_plate: Optional[str] = None
    vehicle_model: Optional[str] = None
    official_title: Optional[str] = None
    notify_email: Optional[bool] = True
    notify_whatsapp: Optional[bool] = True
    subscription_exempt: Optional[bool] = False
    is_superadmin: Optional[bool] = False
    two_factor_enabled: Optional[bool] = False
    two_factor_method: Optional[str] = "totp"

# Unit Schemas
class UnitCreate(BaseModel):
    number: str
    unit_type: str = "apartment"
    sqm: int = 120
    bedrooms: int = 3
    bathrooms: int = 2
    level: int = 1
    status: str = "available"
    image: Optional[str] = None

class UnitUpdateStatus(BaseModel):
    status: str # 'available', 'reserved', 'occupied'

# Registration Request
class RegistrationDecision(BaseModel):
    action: str # 'approve', 'reject'
    notes: Optional[str] = None
    applicant_name: Optional[str] = None
    email: Optional[str] = None
    unit: Optional[str] = None
    role_label: Optional[str] = None

# Payment
class PaymentCreate(BaseModel):
    unit: str
    period: str
    concept: str
    amount: str = "RD$ 6,500.00"
    method: str = "PayPal Online"

class TenantEmitE32Request(BaseModel):
    tenant_name: str
    tenant_cedula: Optional[str] = "034-0000000-0"
    unit: str
    period: Optional[str] = "Octubre 2026"
    amount_dop: Optional[float] = 6500.0
    concept: Optional[str] = None
    payment_method: Optional[str] = "Transferencia Bancaria / PayPal"


# Maintenance
class TicketCreate(BaseModel):
    unit: str
    category: str = "General"
    subject: str
    priority: str = "Media"

# Assembly Vote
class VoteCreate(BaseModel):
    user_id: str
    unit: str
    point_id: str
    option: str # 'A favor', 'En contra', 'Abstención'
    aliquot: str = "4.65%"

# Subscription & PayPal
class PayPalVerifySubscription(BaseModel):
    context: str = "resident" # 'resident' o 'admin'
    user_id: Optional[str] = None
    plan_id: str
    plan_name: str
    period: str = "Mensual"
    price_usd: float
    paypal_sub_id: str
    order_id: Optional[str] = None
    payer_email: Optional[str] = None

class PayPalVerifyOrder(BaseModel):
    order_id: str
    plan_id: str = "admin-plan-monthly"
    plan_name: str = "Licencia SaaS Sistema Condominal Pro"
    period: str = "Mensual"
    price_usd: float = 24.99
    user_id: Optional[str] = None
    context: str = "admin"

class PayPalCancelSubscription(BaseModel):
    context: Optional[str] = "admin"
    user_id: Optional[str] = None
    subscription_id: Optional[str] = None
    reason: Optional[str] = None

# AI Chat Request
class AIChatPrompt(BaseModel):
    prompt: str
    context_type: str = "public" # 'public', 'resident', 'admin'
    user_id: Optional[str] = None
    unit: Optional[str] = None

# Admin Creation & Update Requests
class AdminCreate(BaseModel):
    name: str
    document_id: str
    email: str
    phone: Optional[str] = None
    password: str
    subscription_exempt: Optional[bool] = False

class AdminUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    password: Optional[str] = None
    status: Optional[str] = None
    subscription_exempt: Optional[bool] = None

# Visit Schemas
class VisitCreate(BaseModel):
    visitor: str
    phone: str
    email: Optional[str] = None
    unit: str
    date: str
    time: str
    mode: Optional[str] = "Presencial en Mao"
    notes: Optional[str] = None

class VisitResponse(BaseModel):
    id: str
    visitor: str
    phone: str
    email: Optional[str] = None
    unit: str
    date: str
    time: str
    mode: str
    notes: Optional[str] = None
    status: str
    email_notified: bool = True
    email_notification_date: Optional[str] = None
    confirmed_at: Optional[str] = None
    reminder_sent_at: Optional[str] = None

class VisitUpdateStatus(BaseModel):
    status: str # 'Confirmada', 'Pendiente', 'Cancelada'

# Profile & Account Settings Schemas
class UserProfileUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    avatar_url: Optional[str] = None
    emergency_contact: Optional[str] = None
    emergency_phone: Optional[str] = None
    vehicle_plate: Optional[str] = None
    vehicle_model: Optional[str] = None
    official_title: Optional[str] = None
    notify_email: Optional[bool] = None
    notify_whatsapp: Optional[bool] = None

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

# e-CF E34 Cancellation Schema
class AdminCancelSubscriptionRequest(BaseModel):
    user_email: Optional[str] = None
    reason: Optional[str] = "Cancelación voluntaria de suscripción y rescisión de licencia SaaS"
    modified_encf: Optional[str] = None
    price_usd: Optional[float] = 24.99


# 2FA Schemas
class TwoFactorVerifyLoginRequest(BaseModel):
    challenge_token: str
    code: str
    is_backup_code: Optional[bool] = False


class TwoFactorResendRequest(BaseModel):
    challenge_token: str


class TwoFactorSetupRequest(BaseModel):
    method: str = "totp"  # 'totp' o 'email'


class TwoFactorEnableRequest(BaseModel):
    method: str = "totp"  # 'totp' o 'email'
    code: str
    secret: Optional[str] = None


class TwoFactorDisableRequest(BaseModel):
    current_password: str
    code: Optional[str] = None


# Facturación Electrónica v2 (IMECF Platform /api/v2/ecf/send)
class ECFv2IdDoc(BaseModel):
    fechaLimitePago: Optional[str] = None
    indicadorEnvioDiferido: Optional[str] = None
    tipoIngresos: Optional[str] = None


class ECFv2Comprador(BaseModel):
    rncComprador: str
    razonSocialComprador: str


class ECFv2Totales(BaseModel):
    montoGravadoTotal: Optional[str] = "0.00"
    montoGravadoI1: Optional[str] = None
    montoExento: Optional[str] = "0"
    itbis1: Optional[str] = "18"
    totalItbis: Optional[str] = "0.00"
    totalItbis1: Optional[str] = None
    montoTotal: str
    montoNoFacturable: Optional[str] = "0"


class ECFv2Item(BaseModel):
    indicadorFacturacion: str = "1"
    nombreItem: str
    indicadorBienoServicio: str = "1"
    cantidadItem: str = "1"
    unidadMedida: str = "43"
    precioUnitarioItem: str
    montoItem: str


class ECFv2InformacionReferencia(BaseModel):
    ncfModificado: str
    fechaNcfModificado: str
    codigoModificacion: str = "1"
    razonModificacion: Optional[str] = None


class ECFv2EmitRequest(BaseModel):
    tipoEcf: str = "31"
    tipoPago: Optional[str] = "2"
    idDoc: Optional[ECFv2IdDoc] = None
    comprador: ECFv2Comprador
    totales: ECFv2Totales
    items: List[ECFv2Item]
    informacionReferencia: Optional[ECFv2InformacionReferencia] = None
    context: Optional[str] = "custom_v2"
    user_id: Optional[str] = None
    concept: Optional[str] = None




