import { apiClient } from './apiClient.js';
import { mapManagerTechnician, unwrapItems } from './managerMappers.js';

export const managerTechnicianService = {
  async getTechnicians() {
    const { data } = await apiClient.get('/api/v1/manager/technicians');
    return unwrapItems(data).map(mapManagerTechnician);
  },
};
