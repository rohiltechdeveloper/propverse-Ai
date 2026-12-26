import { ApiServiceError, apiClient } from './apiClient.js';
import { mapManagerComplaint, unwrapItems } from './managerMappers.js';

export const managerComplaintService = {
  async getComplaints(params = {}) {
    const { data } = await apiClient.get('/api/v1/complaints', { params });
    return unwrapItems(data)
      .map(mapManagerComplaint)
      .sort((a, b) => new Date(b.submittedAt) - new Date(a.submittedAt));
  },

  async getComplaintById(complaintId) {
    const { data } = await apiClient.get(`/api/v1/complaints/${complaintId}`);
    return mapManagerComplaint(data);
  },

  async addInternalNote(complaintId, noteText) {
    if (!noteText?.trim()) {
      throw new ApiServiceError('Operational note cannot be empty.', { status: 422 });
    }
    const { data } = await apiClient.post(`/api/v1/complaints/${complaintId}/notes`, {
      note: noteText.trim(),
    });
    return mapManagerComplaint(data);
  },

  async updateStatus(complaintId, status, note = '') {
    const { data } = await apiClient.patch(`/api/v1/complaints/${complaintId}/status`, {
      status,
      note: note.trim() || undefined,
    });
    return mapManagerComplaint(data);
  },

  async attemptTierDowngrade() {
    throw new ApiServiceError(
      'Blocked by safety policy: Tier 1 critical incidents flagged by deterministic backend safety rules cannot be downgraded by a Property Manager.',
      { status: 403, code: 'DETERMINISTIC_SAFETY_LOCK' }
    );
  },
};
