import axios from 'axios';
import { ENV } from '../config/env.js';

const TOKEN_STORAGE_KEY = 'propverse_owner_access_token';
let onUnauthorizedCallback = null;
let inMemoryFallbackToken = null;

export function setAuthToken(token) {
  inMemoryFallbackToken = token || null;
  if (typeof sessionStorage !== 'undefined') {
    if (token) {
      sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  }
}

export function getAuthToken() {
  if (typeof sessionStorage !== 'undefined') {
    return sessionStorage.getItem(TOKEN_STORAGE_KEY);
  }
  return inMemoryFallbackToken;
}

export function registerUnauthorizedHandler(handler) {
  onUnauthorizedCallback = handler;
}

export class ApiServiceError extends Error {
  constructor(message, { status = 500, code = 'API_ERROR', details = null } = {}) {
    super(message);
    this.name = 'ApiServiceError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export const apiClient = axios.create({
  baseURL: ENV.API_BASE_URL,
  timeout: ENV.REQUEST_TIMEOUT_MS,
  headers: {
    'Content-Type': 'application/json',
  },
});

apiClient.interceptors.request.use(
  (config) => {
    const token = getAuthToken();
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    const status = error.response?.status || 0;
    const isTimeout = error.code === 'ECONNABORTED' || /timeout/i.test(error.message || '');
    const serverMessage =
      error.response?.data?.detail ||
      error.response?.data?.message ||
      (isTimeout
        ? 'Request timed out while waiting for the server/AI workflow. Please retry.'
        : status === 0
          ? 'Unable to reach PROPVERSE AI backend server. Ensure FastAPI is running and verify VITE_API_BASE_URL.'
          : error.message || 'An unexpected API error occurred.');

    if (status === 401 && typeof onUnauthorizedCallback === 'function') {
      onUnauthorizedCallback();
    }

    return Promise.reject(
      new ApiServiceError(serverMessage, {
        status,
        code: error.code || 'HTTP_ERROR',
        details: error.response?.data || null,
      })
    );
  }
);
