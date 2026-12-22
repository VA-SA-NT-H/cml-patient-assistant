const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000';

class ApiClient {
  private token: string | null = null;
  private activePatientId: string | null = null;

  setToken(token: string | null) {
    this.token = token;
  }

  setActivePatient(id: string | null) {
    this.activePatientId = id;
  }

  private async request(path: string, options: RequestInit = {}) {
    const headers: Record<string, string> = {
      ...options.headers as Record<string, string>
    };

    if (options.body) {
      headers['Content-Type'] = 'application/json';
    }

    // Cookie (HttpOnly) is the primary credential; Bearer token is the
    // legacy transition fallback until the cookie-only path is verified.
    if (this.token) {
      headers['Authorization'] = `Bearer ${this.token}`;
    }

    // Scope requests to the effective patient (self, or a granted patient
    // for caregivers). Reads AND writes carry it so the backend can enforce
    // viewer/editor access on mutations.
    let url = `${API_BASE}${path}`;
    if (this.activePatientId && !path.includes('patient_id=')) {
      url += `${path.includes('?') ? '&' : '?'}patient_id=${this.activePatientId}`;
    }

    const response = await fetch(url, {
      ...options,
      credentials: 'include',
      headers
    });

    if (response.status === 401) {
      localStorage.removeItem('token');
      this.token = null;
      // Don't redirect for the /auth/me bootstrap probe (401 = logged out,
      // handled by AuthContext) or when already on /login — a full-page
      // reload to the same URL loops mount -> /auth/me -> 401 -> reload.
      const isAuthProbe = path.startsWith('/auth/me');
      if (!isAuthProbe && window.location.pathname !== '/login') {
        window.location.href = '/login';
      }
      throw new Error('Unauthorized');
    }

    return response;
  }

  async get(path: string) {
    return this.request(path);
  }

  async post(path: string, body?: any) {
    if (body === undefined) {
      return this.request(path, { method: 'POST' });
    }
    return this.request(path, {
      method: 'POST',
      body: JSON.stringify(body)
    });
  }

  async put(path: string, body: any) {
    return this.request(path, {
      method: 'PUT',
      body: JSON.stringify(body)
    });
  }

  async patch(path: string, body: any) {
    return this.request(path, {
      method: 'PATCH',
      body: JSON.stringify(body)
    });
  }

  async delete(path: string) {
    return this.request(path, { method: 'DELETE' });
  }

  async hasKey(): Promise<boolean> {
    const response = await this.get('/api/settings/has-key');
    const data = await response.json();
    return data.has_key;
  }

  async validateKey(value: string): Promise<{ valid: boolean; error?: string }> {
    const response = await this.post('/api/settings/validate-key', { value });
    return response.json();
  }

  async saveSetting(key: string, value: string) {
    return this.post('/api/settings', { key, value });
  }

  async deleteSetting(key: string) {
    return this.delete(`/api/settings/${key}`);
  }

  async getSetting(key: string) {
    const response = await this.get(`/api/settings/${key}`);
    return response.json();
  }

  // Caregiver access (invite -> accept -> view or edit, per grant role)
  async inviteCaregiver(email: string, role: 'viewer' | 'editor' = 'viewer') {
    return this.post('/api/access/invites', { email, role });
  }

  async updateInviteRole(id: number, role: 'viewer' | 'editor') {
    return this.patch(`/api/access/invites/${id}`, { role });
  }

  async getInvites() {
    const response = await this.get('/api/access/invites');
    return response.json();
  }

  async deleteInvite(id: number) {
    return this.delete(`/api/access/invites/${id}`);
  }

  async getIncomingInvites() {
    const response = await this.get('/api/access/incoming');
    return response.json();
  }

  async acceptInvite(id: number) {
    return this.post(`/api/access/incoming/${id}/accept`);
  }

  async declineInvite(id: number) {
    return this.post(`/api/access/incoming/${id}/decline`);
  }

  async getAccessPatients() {
    const response = await this.get('/api/access/patients');
    return response.json();
  }

  async getAccessActivity() {
    const response = await this.get('/api/access/activity');
    return response.json();
  }

  /** Download a generated file (PDF/CSV) via a credentialed blob fetch. */
  async downloadFile(path: string, filename: string): Promise<void> {
    const response = await this.request(path);
    if (!response.ok) {
      throw new Error(`Download failed (${response.status})`);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  /** Build a full URL for raw fetch callers, scoped to the active patient. */
  scopeUrl(path: string): string {
    if (!this.activePatientId || path.includes('patient_id=')) {
      return `${API_BASE}${path}`;
    }
    return `${API_BASE}${path}${path.includes('?') ? '&' : '?'}patient_id=${this.activePatientId}`;
  }

  // Patient <-> supporter direct chat
  async getSupporterThreads() {
    const response = await this.get('/api/supporter-messages/threads');
    return response.json();
  }

  async getSupporterMessages(grantId: number, afterId?: number) {
    const qs = afterId ? `?after_id=${afterId}` : '';
    const response = await this.get(`/api/supporter-messages/${grantId}${qs}`);
    return response.json();
  }

  async markSupporterRead(grantId: number) {
    return this.post(`/api/supporter-messages/${grantId}/read`);
  }

  async deleteSupporterMessages(grantId: number, messageIds: number[]): Promise<{ deleted_ids: number[]; deleted_count: number }> {
    const response = await this.post(`/api/supporter-messages/${grantId}/delete`, {
      message_ids: messageIds,
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || `Delete failed (${response.status})`);
    }
    return response.json();
  }

  /** WS URL for supporter chat (ticket-preferred, mirroring getWsUrl). */
  async getSupporterWsUrl(patientId: string | null, grantId: number): Promise<string> {
    const wsBase = API_BASE.replace('http', 'ws');
    const params = new URLSearchParams();
    if (patientId) params.set('patient_id', patientId);
    params.set('grant_id', String(grantId));
    const ticket = await this.getWsTicket();
    if (ticket) {
      params.set('ticket', ticket);
      return `${wsBase}/ws/supporter-chat?${params.toString()}`;
    }
    if (this.token) {
      params.set('token', this.token);
      return `${wsBase}/ws/supporter-chat?${params.toString()}`;
    }
    return `${wsBase}/ws/supporter-chat?${params.toString()}`;
  }

  /** Fetch a short-lived WS ticket from the backend (cookie-authenticated). */
  async getWsTicket(): Promise<string | null> {
    try {
      const response = await this.post('/auth/ws-ticket');
      if (!response.ok) return null;
      const data = await response.json();
      return data.ticket ?? null;
    } catch {
      return null;
    }
  }

  async getWsUrl(): Promise<string> {
    const wsBase = API_BASE.replace('http', 'ws');
    const patient = this.activePatientId
      ? `patient_id=${encodeURIComponent(this.activePatientId)}`
      : '';
    // Preferred: short-lived ticket. Legacy fallback: raw JWT in query param
    // (transition window only; remove after cookie auth is verified).
    const ticket = await this.getWsTicket();
    if (ticket) {
      return `${wsBase}/ws/chat?ticket=${encodeURIComponent(ticket)}${patient ? `&${patient}` : ''}`;
    }
    if (this.token) {
      return `${wsBase}/ws/chat?token=${encodeURIComponent(this.token)}${patient ? `&${patient}` : ''}`;
    }
    // Cookie-only: no query credentials; the server reads auth_token
    return `${wsBase}/ws/chat${patient ? `?${patient}` : ''}`;
  }

  getBaseUrl() {
    return API_BASE;
  }
}

export const apiClient = new ApiClient();
