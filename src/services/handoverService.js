import { apiClient } from './apiClient.js';
import { unwrapItems } from './managerMappers.js';

export const handoverService = {
  async listHandovers() {
    const { data } = await apiClient.get('/api/v1/property-manager/handovers');
    return unwrapItems(data);
  },

  async getHandoverDetail(txId) {
    const { data } = await apiClient.get(`/api/v1/property-manager/handovers/${txId}`);
    return data;
  },

  async acceptHandover(txId, notes = '') {
    const { data } = await apiClient.post(`/api/v1/property-manager/handovers/${txId}/accept`, {
      notes: notes.trim() || null,
    });
    return data;
  },

  async listSharedDocuments(txId) {
    const { data } = await apiClient.get(
      `/api/v1/property-manager/transactions/${txId}/documents`
    );
    return unwrapItems(data);
  },
};
