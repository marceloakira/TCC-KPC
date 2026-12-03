/**
 * AdminService - Cadastro de usuários e atribuições (só administradores)
 *
 * Endpoints do backend:
 *   GET  /admin/users
 *   GET  /admin/topics
 *   POST /admin/users                          {username, password?, topics}
 *   POST /admin/users/{username}/topics        {topics}
 *   POST /admin/users/{username}/adjudications {topic, annotators: [a1, a2]}
 *   POST /admin/users/{username}/password      {password?}
 * Sem senha, o backend gera uma aleatória e a devolve uma única vez
 * (generated_password).
 */
import { API_BASE_URL } from '../../shared/config.js';
import { apiFetch } from '../../shared/http.js';

export class AdminService {
  constructor() {
    this.apiBaseUrl = API_BASE_URL;
  }

  getCurrentToken() {
    try {
      const authStorage = localStorage.getItem('auth-storage-mvvm');
      if (authStorage) {
        return JSON.parse(authStorage).state?.token || null;
      }
    } catch (error) {
      console.warn('Erro ao obter token do localStorage:', error);
    }
    return null;
  }

  /**
   * Mensagem de erro do backend: "detail" é um texto (regras do cadastro)
   * ou uma lista (validação dos campos).
   */
  static errorMessage(status, body) {
    if (status === 403) return 'Apenas administradores podem acessar esta tela.';
    const detail = body?.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      return detail.map((item) => item.msg).join('; ');
    }
    return `Erro ${status} no servidor.`;
  }

  async request(endpoint, options = {}) {
    const token = this.getCurrentToken();
    const headers = { 'Content-Type': 'application/json' };
    if (token) headers['Authorization'] = `Bearer ${token}`;
    const response = await apiFetch(`${this.apiBaseUrl}${endpoint}`, {
      ...options,
      headers,
    });
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(AdminService.errorMessage(response.status, body));
    }
    return body;
  }

  post(endpoint, data) {
    return this.request(endpoint, { method: 'POST', body: JSON.stringify(data) });
  }

  async listUsers() {
    return (await this.request('/admin/users')).users;
  }

  async listTopics() {
    return (await this.request('/admin/topics')).topics;
  }

  createUser(username, password, topics) {
    return this.post('/admin/users', { username, password: password || null, topics });
  }

  assignTopics(username, topics) {
    return this.post(`/admin/users/${encodeURIComponent(username)}/topics`, { topics });
  }

  assignAdjudication(username, topic, annotators) {
    return this.post(
      `/admin/users/${encodeURIComponent(username)}/adjudications`,
      { topic, annotators }
    );
  }

  resetPassword(username, password) {
    return this.post(
      `/admin/users/${encodeURIComponent(username)}/password`,
      { password: password || null }
    );
  }
}

export const adminService = new AdminService();
