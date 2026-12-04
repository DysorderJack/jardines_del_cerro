/**
 * Cliente API Oficial para la Torre Residencial Jardines del Cerro IV
 * Conecta el Frontend con el Servidor Backend FastAPI (Base de Datos + PayPal + Gemini)
 * Incluye fallback automático a almacenamiento local si el backend está desconectado.
 */

class ApiClient {
  constructor() {
    this.remoteApi = 'https://jardines-del-cerro.onrender.com/api';
    this.cloudRunApi = 'https://jardines-del-cerro-976758200291.us-central1.run.app/api';

    const isLocal = !window.location.hostname || window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1' || window.location.protocol === 'file:';
    const isSameHost = window.location.origin && (window.location.hostname.endsWith('run.app') || window.location.hostname.endsWith('onrender.com'));

    if (isLocal) {
      this.baseUrl = 'http://127.0.0.1:8000/api';
    } else if (isSameHost) {
      // Si la web se abre directamente desde el contenedor en Cloud Run o Render
      this.baseUrl = `${window.location.origin}/api`;
    } else {
      // Si se abre desde Vercel u otro dominio externo
      this.baseUrl = this.remoteApi;
    }

    this.isBackendOnline = false;
    this.authToken = localStorage.getItem('jc_auth_token_v1') || '';
    this.checkConnection();

    // Reintentar conexión automáticamente en segundo plano si el backend está despertando
    if (!window._jcBackendPoller) {
      window._jcBackendPoller = setInterval(() => {
        if (!this.isBackendOnline) {
          this.checkConnection();
        }
      }, 10000);
    }
  }

  async checkConnection() {
    const isLocal = !window.location.hostname || window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1' || window.location.protocol === 'file:';
    const isSameHost = window.location.origin && (window.location.hostname.endsWith('run.app') || window.location.hostname.endsWith('onrender.com'));

    // 1. Si estamos en entorno local, probar primero si el backend local (127.0.0.1:8000) está activo
    if (isLocal) {
      try {
        const localRes = await fetch('http://127.0.0.1:8000/health', { signal: AbortSignal.timeout ? AbortSignal.timeout(3000) : undefined });
        if (localRes.ok) {
          this.baseUrl = 'http://127.0.0.1:8000/api';
          this.isBackendOnline = true;
          console.log(`✓ Backend FastAPI conectado localmente en: ${this.baseUrl}`);
          return true;
        }
      } catch (e) {}
    }

    // 2. Si se abre directamente desde el contenedor unificado en Google Cloud Run o Render
    if (isSameHost) {
      try {
        const sameHealth = `${window.location.origin}/health`;
        const resSame = await fetch(sameHealth, { signal: AbortSignal.timeout ? AbortSignal.timeout(5000) : undefined });
        if (resSame.ok) {
          this.baseUrl = `${window.location.origin}/api`;
          this.isBackendOnline = true;
          console.log(`✓ Conectado al backend en el mismo host (Cloud Run): ${this.baseUrl}`);
          return true;
        }
      } catch (eHost) {}
    }

    // 3. Conectar con Backend remoto (Render o Cloud Run si se accede desde Vercel)
    const remoteEndpoints = [this.remoteApi, this.cloudRunApi].filter(Boolean);
    for (const remote of remoteEndpoints) {
      try {
        const remoteHealth = remote.replace('/api', '') + '/health';
        const resRemote = await fetch(remoteHealth, { signal: AbortSignal.timeout ? AbortSignal.timeout(15000) : undefined });
        if (resRemote.ok) {
          this.baseUrl = remote;
          this.isBackendOnline = true;
          console.log(`✓ Conectado al backend en la nube: ${this.baseUrl}`);
          return true;
        }
      } catch (e2) {}
    }

    this.isBackendOnline = false;
    console.log('ℹ Backend FastAPI en espera. Reintentando en segundo plano...');
    return false;
  }

  setAuthToken(token) {
    this.authToken = token || '';
    if (this.authToken) {
      localStorage.setItem('jc_auth_token_v1', this.authToken);
    } else {
      localStorage.removeItem('jc_auth_token_v1');
    }
  }

  clearAuthToken() {
    this.setAuthToken('');
  }

  getAuthHeaders(extra = {}) {
    const headers = { ...extra };
    if (this.authToken) {
      headers['Authorization'] = `Bearer ${this.authToken}`;
    }
    return headers;
  }

  // Autenticación
  async login(documentId, password = '1234') {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ document_id: documentId, password })
      });
      const data = await res.json().catch(() => ({}));
      if (data && data.token) {
        this.setAuthToken(data.token);
      }
      data._httpStatus = res.status;
      return data;
    } catch (e) {
      console.warn('Fallo en login de API:', e);
      return null;
    }
  }

  // =========================================================================
  // Autenticación en Dos Factores (2FA) - Todos los Usuarios
  // =========================================================================

  async verify2FA(challengeToken, code, isBackupCode = false) {
    try {
      const res = await fetch(`${this.baseUrl}/auth/2fa/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          challenge_token: challengeToken,
          code: (code || '').trim(),
          is_backup_code: Boolean(isBackupCode)
        })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return { success: false, detail: data.detail || 'Código 2FA inválido', _httpStatus: res.status };
      }
      if (data && data.token) {
        this.setAuthToken(data.token);
      }
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async resend2FAEmail(challengeToken) {
    try {
      const res = await fetch(`${this.baseUrl}/auth/2fa/resend-email`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ challenge_token: challengeToken })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return { success: false, detail: data.detail || 'No se pudo reenviar el código' };
      }
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async get2FAStatus(identifier) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/auth/2fa/status/${encodeURIComponent(identifier)}`, {
        headers: this.getAuthHeaders()
      });
      if (res.ok) return await res.json();
      return null;
    } catch (e) {
      return null;
    }
  }

  async setup2FA(identifier, method = 'totp') {
    try {
      const res = await fetch(`${this.baseUrl}/auth/2fa/setup/${encodeURIComponent(identifier)}`, {
        method: 'POST',
        headers: this.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ method })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return { success: false, detail: data.detail || 'Error al iniciar configuración 2FA' };
      }
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async enable2FA(identifier, method, code, secret = null) {
    try {
      const res = await fetch(`${this.baseUrl}/auth/2fa/enable/${encodeURIComponent(identifier)}`, {
        method: 'POST',
        headers: this.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ method, code: (code || '').trim(), secret })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return { success: false, detail: data.detail || 'Código inválido para activar 2FA' };
      }
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async disable2FA(identifier, currentPassword, code = null) {
    try {
      const res = await fetch(`${this.baseUrl}/auth/2fa/disable/${encodeURIComponent(identifier)}`, {
        method: 'POST',
        headers: this.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ current_password: currentPassword, code: code ? code.trim() : null })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return { success: false, detail: data.detail || 'No se pudo desactivar 2FA' };
      }
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  // =========================================================================
  // Trazabilidad & Auditoría del Sistema (Exclusivo Administración)
  // =========================================================================

  async getAuditLogs(params = {}) {
    if (!this.isBackendOnline) return null;
    try {
      const qs = new URLSearchParams();
      if (params.module && params.module !== 'ALL') qs.set('module', params.module);
      if (params.severity && params.severity !== 'ALL') qs.set('severity', params.severity);
      if (params.search) qs.set('search', params.search);
      if (params.date_from) qs.set('date_from', params.date_from);
      if (params.date_to) qs.set('date_to', params.date_to);
      if (params.limit) qs.set('limit', String(params.limit));
      const res = await fetch(`${this.baseUrl}/admin/audit-logs?${qs.toString()}`, {
        headers: this.getAuthHeaders()
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return { success: false, detail: data.detail || 'Acceso denegado a trazabilidad', _httpStatus: res.status };
      }
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async getAuditStats() {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/admin/audit-logs/stats`, {
        headers: this.getAuthHeaders()
      });
      if (res.ok) return await res.json();
      return null;
    } catch (e) {
      return null;
    }
  }

  async downloadAuditLogsCsv(params = {}) {
    const qs = new URLSearchParams();
    if (params.module && params.module !== 'ALL') qs.set('module', params.module);
    if (params.severity && params.severity !== 'ALL') qs.set('severity', params.severity);
    if (params.search) qs.set('search', params.search);
    if (params.date_from) qs.set('date_from', params.date_from);
    if (params.date_to) qs.set('date_to', params.date_to);
    const res = await fetch(`${this.baseUrl}/admin/audit-logs/export?${qs.toString()}`, {
      headers: this.getAuthHeaders()
    });
    if (!res.ok) {
      throw new Error('No autorizado o error al exportar trazabilidad.');
    }
    const blob = await res.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `Trazabilidad_Jardines_del_Cerro_${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
  }

  // =========================================================================
  // Respaldos & Backups en formato .SQL (Exclusivo Administración)
  // =========================================================================

  async listBackups() {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/admin/backups`, {
        headers: this.getAuthHeaders()
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        return { success: false, detail: data.detail || 'No autorizado para gestionar respaldos', _httpStatus: res.status };
      }
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async createServerBackup(label = 'manual', note = '') {
    try {
      const res = await fetch(`${this.baseUrl}/admin/backups/create`, {
        method: 'POST',
        headers: this.getAuthHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ label, note })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) return { success: false, detail: data.detail || 'Error al crear respaldo .sql' };
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async downloadLiveSqlBackup() {
    const res = await fetch(`${this.baseUrl}/admin/backups/export-now`, {
      headers: this.getAuthHeaders()
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Error al generar descarga .sql');
    }
    const disp = res.headers.get('Content-Disposition') || '';
    const match = disp.match(/filename="?([^"]+)"?/i);
    const filename = match ? match[1] : `Backup_Jardines_del_Cerro_IV_${new Date().toISOString().slice(0, 10)}.sql`;
    const blob = await res.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
    return filename;
  }

  async downloadSavedBackup(filename) {
    const res = await fetch(`${this.baseUrl}/admin/backups/download/${encodeURIComponent(filename)}`, {
      headers: this.getAuthHeaders()
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Error al descargar el archivo .sql');
    }
    const blob = await res.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
  }

  async previewSavedBackup(filename) {
    try {
      const res = await fetch(`${this.baseUrl}/admin/backups/preview/${encodeURIComponent(filename)}`, {
        headers: this.getAuthHeaders()
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) return { success: false, detail: data.detail || 'Error al previsualizar respaldo' };
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async restoreSavedBackup(filename) {
    try {
      const res = await fetch(`${this.baseUrl}/admin/backups/restore/file/${encodeURIComponent(filename)}`, {
        method: 'POST',
        headers: this.getAuthHeaders()
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) return { success: false, detail: data.detail || 'Error al restaurar respaldo' };
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async restoreUploadedSqlBackup(file) {
    try {
      const formData = new FormData();
      formData.append('file', file);
      const res = await fetch(`${this.baseUrl}/admin/backups/restore/upload`, {
        method: 'POST',
        headers: this.getAuthHeaders(),
        body: formData
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) return { success: false, detail: data.detail || 'Error al restaurar archivo .sql' };
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async deleteSavedBackup(filename) {
    try {
      const res = await fetch(`${this.baseUrl}/admin/backups/${encodeURIComponent(filename)}`, {
        method: 'DELETE',
        headers: this.getAuthHeaders()
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) return { success: false, detail: data.detail || 'Error al eliminar respaldo' };
      return data;
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  // Registro con archivo de contrato notariado
  async registerWithContract(formData) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/auth/register`, {
        method: 'POST',
        body: formData // multipart/form-data
      });
      const data = await res.json();
      if (!res.ok) {
        return { success: false, error: data.detail || 'Error al procesar el registro en el servidor' };
      }
      return data;
    } catch (e) {
      console.warn('Fallo en registro de API:', e);
      return { success: false, error: 'No se pudo contactar con el servidor de autenticación' };
    }
  }

  // Crear Administrador
  async createAdmin(payload) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/admin/create-admin`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      return await res.json();
    } catch (e) {
      console.warn('Fallo en createAdmin API:', e);
      return null;
    }
  }

  // Obtener lista completa de administradores (Super Administrador)
  async getAdministrators() {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/admin/administrators`);
      return await res.json();
    } catch (e) {
      console.warn('Fallo en getAdministrators API:', e);
      return null;
    }
  }

  // Actualizar Administrador
  async updateAdministrator(adminId, payload) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/admin/administrators/${encodeURIComponent(adminId)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      return await res.json();
    } catch (e) {
      console.warn('Fallo en updateAdministrator API:', e);
      return null;
    }
  }

  // Eliminar Administrador
  async deleteAdministrator(adminId) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/admin/administrators/${encodeURIComponent(adminId)}`, {
        method: 'DELETE'
      });
      return await res.json();
    } catch (e) {
      console.warn('Fallo en deleteAdministrator API:', e);
      return null;
    }
  }

  // Alternar Exención de Suscripción de Administrador
  async toggleAdminExemption(adminId) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/admin/administrators/${encodeURIComponent(adminId)}/toggle-exemption`, {
        method: 'POST'
      });
      return await res.json();
    } catch (e) {
      console.warn('Fallo en toggleAdminExemption API:', e);
      return null;
    }
  }

  // Solicitudes de Registro (Auditoría Admin)
  async getAdminRequests() {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/admin/requests`);
      return await res.json();
    } catch (e) {
      return null;
    }
  }

  async decideRegistrationRequest(reqId, action, extraData = {}) {
    try {
      const payload = { action, ...extraData };
      const res = await fetch(`${this.baseUrl}/admin/requests/${reqId}/decision`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        this.isBackendOnline = true;
        return await res.json();
      } else {
        const errData = await res.json().catch(() => null);
        console.warn('Backend decision status:', res.status, errData);
        return errData;
      }
    } catch (e) {
      console.warn('Fallo en petición de decisión al backend:', e);
      return null;
    }
  }

  // Eliminar solicitud de registro (para pruebas o cancelaciones)
  async deleteRegistrationRequest(reqId) {
    try {
      const res = await fetch(`${this.baseUrl}/admin/requests/${encodeURIComponent(reqId)}`, {
        method: 'DELETE'
      });
      return await res.json();
    } catch (e) {
      console.warn('Fallo al eliminar solicitud en backend:', e);
      return null;
    }
  }

  // Desvincular y eliminar inquilino / residente
  async deleteResident(identifier) {
    try {
      const res = await fetch(`${this.baseUrl}/admin/residents/${encodeURIComponent(identifier)}`, {
        method: 'DELETE'
      });
      return await res.json();
    } catch (e) {
      console.warn('Fallo al desvincular residente en backend:', e);
      return null;
    }
  }

  // Envío de correo de prueba para diagnóstico SMTP
  async sendTestEmail(email) {
    try {
      const res = await fetch(`${this.baseUrl}/admin/send-test-email?email=${encodeURIComponent(email)}`, {
        method: 'POST'
      });
      if (!res.ok) {
        const errorText = await res.text().catch(() => '');
        return { success: false, error: `Error HTTP ${res.status} desde el servidor: ${errorText || 'Error interno temporal'}` };
      }
      return await res.json();
    } catch (e) {
      return { success: false, error: `No se pudo conectar con el servidor: ${e.message}` };
    }
  }

  // Pagos y Comprobantes Fiscales NCF
  async processPayment(payload) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/payments/pay`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      return await res.json();
    } catch (e) {
      return null;
    }
  }

  // PayPal Subscriptions
  async getPayPalConfig() {
    if (!this.isBackendOnline) {
      await this.checkConnection();
    }
    const targetUrl = this.baseUrl || this.remoteApi;
    try {
      const res = await fetch(`${targetUrl}/paypal/config`);
      if (res.ok) {
        this.isBackendOnline = true;
        this.baseUrl = targetUrl;
        return await res.json();
      }
    } catch (e) {
      console.warn('Error obteniendo config de PayPal:', e);
    }
    return null;
  }

  async verifyPayPalSubscription(payload) {
    if (!this.isBackendOnline) {
      await this.checkConnection();
    }
    const targetUrl = this.baseUrl || this.remoteApi;
    try {
      const res = await fetch(`${targetUrl}/paypal/verify-subscription`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        return {
          success: false,
          detail: data?.detail || `Error HTTP ${res.status} al verificar la suscripción con PayPal / IMECF`
        };
      }
      this.isBackendOnline = true;
      this.baseUrl = targetUrl;
      return data;
    } catch (e) {
      console.error('Error en verifyPayPalSubscription:', e);
      return { success: false, detail: `Error de conexión con el backend (${targetUrl}): ${e.message || 'Verifica el servicio en Render'}` };
    }
  }

  async verifyPayPalOrder(payload) {
    if (!this.isBackendOnline) {
      await this.checkConnection();
    }
    const targetUrl = this.baseUrl || this.remoteApi;
    try {
      const res = await fetch(`${targetUrl}/paypal/verify-order`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        return {
          success: false,
          detail: data?.detail || `Error HTTP ${res.status} al verificar la orden con PayPal / IMECF`
        };
      }
      this.isBackendOnline = true;
      this.baseUrl = targetUrl;
      return data;
    } catch (e) {
      console.error('Error en verifyPayPalOrder:', e);
      return { success: false, detail: `Error de conexión con el backend (${targetUrl}): ${e.message || 'Verifica el servicio en Render'}` };
    }
  }

  // Facturación Electrónica e-CF DGII (Ley 32-23)
  async getAdminSubscriptionInvoice(userId) {
    if (!this.isBackendOnline) {
      await this.checkConnection();
    }
    const targetUrl = this.baseUrl || this.remoteApi;
    try {
      const res = await fetch(`${targetUrl}/ecf/subscription-invoice?user_id=${encodeURIComponent(userId || 'gerencia@jardinesdelcerro.do')}`);
      if (res.ok) {
        this.isBackendOnline = true;
        this.baseUrl = targetUrl;
        return await res.json();
      }
    } catch (e) {}
    return null;
  }

  async getEcfInvoice(encf) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/ecf/invoice/${encodeURIComponent(encf)}`);
      return await res.json();
    } catch (e) {
      return null;
    }
  }

  getPrintableInvoiceUrl(encf) {
    return `${this.baseUrl || 'http://localhost:8000/api'}/ecf/invoice/${encodeURIComponent(encf)}/print`;
  }

  // Facturación Electrónica e-CF Tipo E32 / R32 para Inquilinos
  async getTenantPayments(period = 'Octubre 2026') {
    const isLocal = !window.location.hostname || window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1' || window.location.protocol === 'file:';
    const candidateUrls = [];
    if (this.baseUrl) candidateUrls.push(this.baseUrl);
    if (this.remoteApi && !candidateUrls.includes(this.remoteApi)) candidateUrls.push(this.remoteApi);
    if (isLocal && !candidateUrls.includes('http://127.0.0.1:8000/api')) candidateUrls.push('http://127.0.0.1:8000/api');

    for (const base of candidateUrls) {
      try {
        const res = await fetch(`${base}/ecf/tenant-payments?period=${encodeURIComponent(period)}`, {
          signal: AbortSignal.timeout ? AbortSignal.timeout(12000) : undefined
        });
        if (res.ok) {
          this.isBackendOnline = true;
          this.baseUrl = base;
          return await res.json();
        }
      } catch (e) {}
    }
    return null;
  }

  async emitTenantE32(payload) {
    const isLocal = !window.location.hostname || window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1' || window.location.protocol === 'file:';
    const candidateUrls = [];
    if (this.baseUrl) candidateUrls.push(this.baseUrl);
    if (this.remoteApi && !candidateUrls.includes(this.remoteApi)) candidateUrls.push(this.remoteApi);
    if (isLocal && !candidateUrls.includes('http://127.0.0.1:8000/api')) candidateUrls.push('http://127.0.0.1:8000/api');

    for (const base of candidateUrls) {
      try {
        const res = await fetch(`${base}/ecf/emit-e32`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
          signal: AbortSignal.timeout ? AbortSignal.timeout(20000) : undefined
        });
        if (res.ok) {
          this.isBackendOnline = true;
          this.baseUrl = base;
          return await res.json();
        }
      } catch (e) {}
    }
    return null;
  }

  // Nota de Crédito Electrónica e-CF Tipo E34 / R34 por Cancelación de Suscripción
  async emitAdminE34Cancellation(payload = {}) {
    const isLocal = !window.location.hostname || window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1' || window.location.protocol === 'file:';
    const candidateUrls = [];
    if (this.baseUrl) candidateUrls.push(this.baseUrl);
    if (this.remoteApi && !candidateUrls.includes(this.remoteApi)) candidateUrls.push(this.remoteApi);
    if (isLocal && !candidateUrls.includes('http://127.0.0.1:8000/api')) candidateUrls.push('http://127.0.0.1:8000/api');

    for (const base of candidateUrls) {
      try {
        const res = await fetch(`${base}/ecf/emit-e34`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
          signal: AbortSignal.timeout ? AbortSignal.timeout(20000) : undefined
        });
        if (res.ok) {
          this.isBackendOnline = true;
          this.baseUrl = base;
          return await res.json();
        }
      } catch (e) {}
    }
    return null;
  }

  // Inteligencia Artificial (Google Gemini)
  async chatAI(prompt, contextType = 'public', userId = null, unit = null) {
    const isLocal = !window.location.hostname || window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1' || window.location.protocol === 'file:';
    const candidateUrls = [];
    if (this.baseUrl) candidateUrls.push(this.baseUrl);
    if (this.remoteApi && !candidateUrls.includes(this.remoteApi)) candidateUrls.push(this.remoteApi);
    if (isLocal && !candidateUrls.includes('http://127.0.0.1:8000/api')) candidateUrls.push('http://127.0.0.1:8000/api');

    let lastError = null;
    for (const base of candidateUrls) {
      try {
        const res = await fetch(`${base}/ai/chat`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            prompt,
            context_type: contextType,
            user_id: userId,
            unit: unit
          }),
          signal: AbortSignal.timeout ? AbortSignal.timeout(35000) : undefined
        });
        if (res.ok) {
          const data = await res.json();
          this.isBackendOnline = true;
          this.baseUrl = base;
          return data;
        } else {
          const errData = await res.json().catch(() => null);
          lastError = errData?.detail || errData?.error || `Error HTTP ${res.status}`;
        }
      } catch (e) {
        lastError = e.message;
        console.warn(`Fallo al consultar Gemini en ${base}:`, e);
      }
    }
    return { success: false, error: lastError || 'No se pudo contactar con el backend' };
  }

  async getAIStatus() {
    const isLocal = !window.location.hostname || window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1' || window.location.protocol === 'file:';
    const urls = [];
    if (this.baseUrl) urls.push(`${this.baseUrl}/ai/status`);
    if (this.remoteApi && !urls.includes(`${this.remoteApi}/ai/status`)) urls.push(`${this.remoteApi}/ai/status`);
    if (isLocal && !urls.includes('http://127.0.0.1:8000/api/ai/status')) urls.push('http://127.0.0.1:8000/api/ai/status');

    for (const u of urls) {
      try {
        const res = await fetch(u, { signal: AbortSignal.timeout ? AbortSignal.timeout(10000) : undefined });
        if (res.ok) {
          this.isBackendOnline = true;
          return await res.json();
        }
      } catch (e) {}
    }
    return null;
  }

  async testAIConnection(apiKey = null) {
    const isLocal = !window.location.hostname || window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1' || window.location.protocol === 'file:';
    const candidateEndpoints = [];
    if (this.baseUrl) {
      candidateEndpoints.push(apiKey ? `${this.baseUrl}/ai/test-connection?api_key=${encodeURIComponent(apiKey)}` : `${this.baseUrl}/ai/test-connection`);
    }
    if (this.remoteApi) {
      const remoteEndpoint = apiKey ? `${this.remoteApi}/ai/test-connection?api_key=${encodeURIComponent(apiKey)}` : `${this.remoteApi}/ai/test-connection`;
      if (!candidateEndpoints.includes(remoteEndpoint)) {
        candidateEndpoints.push(remoteEndpoint);
      }
    }
    if (isLocal) {
      const localEndpoint = apiKey ? `http://127.0.0.1:8000/api/ai/test-connection?api_key=${encodeURIComponent(apiKey)}` : `http://127.0.0.1:8000/api/ai/test-connection`;
      if (!candidateEndpoints.includes(localEndpoint)) {
        candidateEndpoints.push(localEndpoint);
      }
    }

    let lastError = 'No se pudo contactar con el backend';
    for (const url of candidateEndpoints) {
      try {
        const res = await fetch(url, {
          method: 'POST',
          signal: AbortSignal.timeout ? AbortSignal.timeout(25000) : undefined
        });
        if (res.ok) {
          const data = await res.json();
          this.isBackendOnline = true;
          return data;
        } else {
          const errData = await res.json().catch(() => null);
          lastError = errData?.detail || `Error HTTP ${res.status}`;
        }
      } catch (e) {
        lastError = e.message;
      }
    }
    return { success: false, error: lastError };
  }

  // Agenda de Visitas & Citas
  async createVisit(payload) {
    try {
      const res = await fetch(`${this.baseUrl}/visits`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      if (res.ok) {
        this.isBackendOnline = true;
        return await res.json();
      }
      return null;
    } catch (e) {
      console.warn('Fallo al sincronizar cita con backend:', e);
      return null;
    }
  }

  async getVisits() {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/visits`);
      if (res.ok) return await res.json();
      return null;
    } catch (e) {
      return null;
    }
  }

  async confirmVisit(visitId) {
    try {
      const res = await fetch(`${this.baseUrl}/visits/${encodeURIComponent(visitId)}/confirm`, {
        method: 'POST'
      });
      if (res.ok) {
        this.isBackendOnline = true;
        return await res.json();
      }
      const err = await res.json().catch(() => ({}));
      return { success: false, detail: err.detail || 'Error al confirmar cita' };
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async sendVisitReminder(visitId) {
    try {
      const res = await fetch(`${this.baseUrl}/visits/${encodeURIComponent(visitId)}/reminder`, {
        method: 'POST'
      });
      if (res.ok) {
        this.isBackendOnline = true;
        return await res.json();
      }
      const err = await res.json().catch(() => ({}));
      return { success: false, detail: err.detail || 'Error al despachar recordatorio' };
    } catch (e) {
      return { success: false, detail: e.message };
    }
  }

  async deleteVisit(visitId) {
    try {
      const res = await fetch(`${this.baseUrl}/visits/${encodeURIComponent(visitId)}`, {
        method: 'DELETE'
      });
      if (res.ok) return await res.json();
      return null;
    } catch (e) {
      return null;
    }
  }

  // =========================================================================
  // Perfil de Usuario & Configuración de Cuenta
  // =========================================================================

  async getProfile(identifier) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/auth/profile/${encodeURIComponent(identifier)}`);
      if (res.ok) return await res.json();
      return null;
    } catch (e) {
      console.warn('Fallo en getProfile API:', e);
      return null;
    }
  }

  async updateProfile(identifier, payload) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/auth/profile/${encodeURIComponent(identifier)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) {
        return { success: false, detail: data.detail || 'Error al actualizar perfil' };
      }
      return data;
    } catch (e) {
      console.warn('Fallo en updateProfile API:', e);
      return { success: false, detail: e.message };
    }
  }

  async changePassword(identifier, currentPassword, newPassword) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/auth/change-password/${encodeURIComponent(identifier)}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword })
      });
      const data = await res.json();
      if (!res.ok) {
        return { success: false, detail: data.detail || 'Error al cambiar contraseña' };
      }
      return data;
    } catch (e) {
      console.warn('Fallo en changePassword API:', e);
      return { success: false, detail: e.message };
    }
  }

  async uploadAvatar(identifier, file) {
    if (!this.isBackendOnline) return null;
    try {
      const formData = new FormData();
      formData.append('file', file);
      const res = await fetch(`${this.baseUrl}/auth/upload-avatar/${encodeURIComponent(identifier)}`, {
        method: 'POST',
        body: formData
      });
      const data = await res.json();
      if (!res.ok) {
        return { success: false, detail: data.detail || 'Error al subir foto de perfil' };
      }
      return data;
    } catch (e) {
      console.warn('Fallo en uploadAvatar API:', e);
      return { success: false, detail: e.message };
    }
  }

  async deleteAvatar(identifier) {
    if (!this.isBackendOnline) return null;
    try {
      const res = await fetch(`${this.baseUrl}/auth/avatar/${encodeURIComponent(identifier)}`, {
        method: 'DELETE'
      });
      if (res.ok) return await res.json();
      return null;
    } catch (e) {
      console.warn('Fallo en deleteAvatar API:', e);
      return null;
    }
  }
}

// Instancia global del cliente de API
window.apiClient = new ApiClient();

