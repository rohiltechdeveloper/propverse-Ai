import { ApiServiceError, apiClient } from './apiClient.js';
import { mapComplaint, unwrapItems } from './mappers.js';

export const complaintService = {
  async getComplaints() {
    const { data } = await apiClient.get('/api/v1/complaints', {
      params: { page_size: 100 },
    });
    return unwrapItems(data).map(mapComplaint);
  },

  async getComplaintById(complaintId) {
    const { data } = await apiClient.get(`/api/v1/complaints/${complaintId}`);
    return mapComplaint(data);
  },

  async requestTierAdjustment() {
    throw new ApiServiceError(
      'Owner portal is read-only for daily complaint triage and tier overrides. Please coordinate with your assigned Property Manager or safety officer.',
      { status: 403, code: 'OWNER_READ_ONLY_COMPLAINT_TRIAGE' }
    );
  },
};
