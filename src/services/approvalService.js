import { ApiServiceError, apiClient } from './apiClient.js';
import { mapApproval, unwrapItems } from './mappers.js';

export const approvalService = {
  async getApprovals() {
    const { data } = await apiClient.get('/api/v1/approvals', {
      params: { page_size: 100 },
    });
    return unwrapItems(data).map(mapApproval);
  },

  async submitApprovalDecision(approvalId, { decision, comment = '' }) {
    const validDecisions = ['approved', 'rejected', 'more_info_requested'];
    if (!validDecisions.includes(decision)) {
      throw new ApiServiceError('Invalid approval decision.', { status: 400 });
    }
    if ((decision === 'rejected' || decision === 'more_info_requested') && !comment.trim()) {
      throw new ApiServiceError('A reason or clarification note is required for this action.', {
        status: 422,
      });
    }

    const actionMap = {
      approved: 'approve',
      rejected: 'reject',
      more_info_requested: 'request-info',
    };
    const { data } = await apiClient.post(
      `/api/v1/approvals/${approvalId}/${actionMap[decision]}`,
      { comment: comment.trim() || undefined }
    );
    return mapApproval(data);
  },
};
