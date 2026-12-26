import { ApiServiceError, apiClient } from './apiClient.js';
import { mapManagerApproval, unwrapItems } from './managerMappers.js';

function toOptionalInt(val) {
  if (val === null || val === undefined || val === '') return null;
  const n = Number(val);
  return Number.isNaN(n) ? null : n;
}

export const managerApprovalService = {
  async getApprovals() {
    const { data } = await apiClient.get('/api/v1/approvals');
    return unwrapItems(data)
      .map(mapManagerApproval)
      .sort((a, b) => new Date(b.submittedAt || 0) - new Date(a.submittedAt || 0));
  },

  async createApprovalRequest({
    propertyId,
    relatedComplaintId = null,
    relatedRepairId = null,
    requestType,
    title,
    description,
    requestedAmount,
  }) {
    if (!propertyId || !title?.trim() || !description?.trim()) {
      throw new ApiServiceError('Property, title, and justification description are required.', {
        status: 422,
      });
    }
    const { data } = await apiClient.post('/api/v1/approvals', {
      property_id: Number(propertyId),
      booking_id: toOptionalInt(relatedComplaintId),
      repair_job_id: toOptionalInt(relatedRepairId),
      request_type: requestType || 'major_repair_approval',
      title: title.trim(),
      description: description.trim(),
      estimated_amount_aed: requestedAmount ? Number(requestedAmount) : null,
      is_emergency_post_review: requestType === 'emergency_post_review' || requestType === 'emergency_repair_review',
    });
    return mapManagerApproval(data);
  },

  async resubmitAfterClarification(approvalId, explanation) {
    if (!explanation?.trim()) {
      throw new ApiServiceError('Clarification details are required to resubmit.', {
        status: 422,
      });
    }
    const { data } = await apiClient.post(`/api/v1/approvals/${approvalId}/resubmit`, {
      explanation: explanation.trim(),
    });
    return mapManagerApproval(data);
  },

  // Explicit guardrail: Property Managers cannot approve their own owner-level approval requests.
  async approveRequestBlocked() {
    throw new ApiServiceError(
      'Permission denied: Property Managers cannot approve their own owner-level approval requests.',
      { status: 403, code: 'MANAGER_CANNOT_SELF_APPROVE' }
    );
  },
};
