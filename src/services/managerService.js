import { ApiServiceError, apiClient } from './apiClient.js';
import { mapManager, mapManagerAssignment, unwrapItems } from './mappers.js';

export const managerService = {
  async getManagers() {
    const [mgrRes, asgRes] = await Promise.all([
      apiClient.get('/api/v1/owner/managers'),
      apiClient.get('/api/v1/manager-assignments', {
        params: { include_history: true, page_size: 200 },
      }),
    ]);
    const assignments = unwrapItems(asgRes.data).map(mapManagerAssignment);
    return unwrapItems(mgrRes.data).map((m) => mapManager(m, assignments));
  },

  async getAssignments() {
    const { data } = await apiClient.get('/api/v1/manager-assignments', {
      params: { include_history: true, page_size: 200 },
    });
    return unwrapItems(data).map(mapManagerAssignment);
  },

  async inviteManager({
    name,
    email,
    phone,
    company = 'Independent Management',
    specialization = 'General Property Operations',
    notes = '',
    propertyIds = [],
  }) {
    if (!name?.trim() || !email?.trim()) {
      throw new ApiServiceError('Manager name and email are required.', { status: 422 });
    }
    const parsedPropertyIds = propertyIds.map((pid) => {
      const n = Number(pid);
      return Number.isFinite(n) && String(n) === String(pid) ? n : pid;
    });
    const { data } = await apiClient.post('/api/v1/owner/managers/invite', {
      name,
      email,
      phone,
      company,
      specialization,
      notes,
      property_ids: parsedPropertyIds,
    });
    return {
      manager: mapManager(data.manager, []),
      assignments: unwrapItems(data.assignments).map(mapManagerAssignment),
    };
  },

  async assignOrReassignProperty({ propertyId, managerId, notes = '', reason = '' }) {
    if (!propertyId || !managerId) {
      throw new ApiServiceError('Property and manager are required.', { status: 422 });
    }
    const numericManagerId = Number(managerId);
    const { data } = await apiClient.post(
      `/api/v1/properties/${propertyId}/manager-assignments`,
      {
        manager_id:
          Number.isFinite(numericManagerId) && String(numericManagerId) === String(managerId)
            ? numericManagerId
            : managerId,
        notes,
        reason,
      }
    );
    return mapManagerAssignment(data);
  },

  async removeAssignment(assignmentId, reason = '') {
    if (!reason.trim()) {
      throw new ApiServiceError('Please provide a reason for removing this assignment.', {
        status: 422,
      });
    }
    const { data } = await apiClient.post(
      `/api/v1/manager-assignments/${assignmentId}/end`,
      { status: 'removed', end_reason: reason.trim() }
    );
    return mapManagerAssignment(data);
  },
};
