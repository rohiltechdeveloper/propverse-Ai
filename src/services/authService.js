import { OWNER_ALLOWED_ROLES } from '../constants/domain.js';
import { ApiServiceError, apiClient, getAuthToken, setAuthToken } from './apiClient.js';
import {
  mapNotificationPreferencesFromApi,
  mapNotificationPreferencesToApi,
  mapUser,
} from './mappers.js';

export function isOwnerAuthorizedRole(role) {
  return OWNER_ALLOWED_ROLES.includes(role);
}

export const authService = {
  async registerOwner({ name, email, phone, password, companyName, reraOwnerId, city }) {
    if (!name?.trim() || !email?.trim() || !password) {
      throw new ApiServiceError('Name, email, and password are required.', { status: 400 });
    }
    const { data } = await apiClient.post('/api/v1/auth/register-owner', {
      name: name.trim(),
      email: email.trim(),
      phone: phone?.trim() || undefined,
      password,
      company_name: companyName?.trim() || undefined,
      rera_id: reraOwnerId?.trim() || undefined,
      city: city?.trim() || 'Dubai, UAE',
    });
    const accessToken = data.access_token || data.token;
    if (accessToken) {
      setAuthToken(accessToken);
    }
    return { accessToken, user: mapUser(data.user) };
  },

  async login({ email, password }) {
    if (!email?.trim() || !password) {
      throw new ApiServiceError('Email and password are required.', { status: 400 });
    }
    const { data } = await apiClient.post('/api/v1/auth/login', {
      email: email.trim(),
      password,
    });
    const accessToken = data.access_token || data.token;
    if (accessToken) {
      setAuthToken(accessToken);
    }
    return { accessToken, user: mapUser(data.user) };
  },

  async getCurrentUser() {
    const token = getAuthToken();
    if (!token) return null;
    // Clear any stale demo token from earlier sessions so user is prompted to log in
    if (token.startsWith('demo-')) {
      setAuthToken(null);
      return null;
    }

    const [{ data: userData }, prefsRes] = await Promise.all([
      apiClient.get('/api/v1/auth/me'),
      apiClient.get('/api/v1/notifications/preferences').catch(() => ({ data: null })),
    ]);
    return mapUser(userData, prefsRes?.data || null);
  },

  async logout() {
    try {
      await apiClient.post('/api/v1/auth/logout');
    } catch {
      // Clear local token even if server session already expired
    }
    setAuthToken(null);
  },

  async updateProfile(profilePayload) {
    const apiPayload = {
      name: profilePayload.name,
      phone: profilePayload.phone,
      company_name: profilePayload.companyName,
      rera_id: profilePayload.reraOwnerId,
      city: profilePayload.city,
      timezone: profilePayload.timezone,
    };
    const { data } = await apiClient.patch('/api/v1/auth/me', apiPayload);
    return mapUser(data);
  },

  async updateNotificationPreferences(preferences) {
    const { data } = await apiClient.patch(
      '/api/v1/notifications/preferences',
      mapNotificationPreferencesToApi(preferences)
    );
    return mapNotificationPreferencesFromApi(data);
  },

  async updateApprovalThreshold(approvalThresholdAed) {
    const parsed = Number(approvalThresholdAed);
    if (!Number.isFinite(parsed) || parsed < 0) {
      throw new ApiServiceError('Approval threshold must be a valid non-negative number.', {
        status: 422,
      });
    }
    const { data } = await apiClient.patch('/api/v1/auth/owner/threshold', {
      approval_threshold_aed: parsed,
    });
    return mapUser(data);
  },

  async changePassword({ currentPassword, newPassword }) {
    if (!currentPassword || !newPassword) {
      throw new ApiServiceError('Current and new password are required.', { status: 400 });
    }
    const { data } = await apiClient.put('/api/v1/auth/change-password', {
      current_password: currentPassword,
      new_password: newPassword,
    });
    return data;
  },
};
