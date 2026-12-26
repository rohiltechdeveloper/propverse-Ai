import { ApiServiceError, apiClient } from './apiClient.js';
import { mapManagerRepair, unwrapItems } from './managerMappers.js';

export const managerRepairService = {
  async getRepairs(params = {}) {
    const { data } = await apiClient.get('/api/v1/repairs', { params });
    return unwrapItems(data)
      .map(mapManagerRepair)
      .sort((a, b) => new Date(b.startDate || 0) - new Date(a.startDate || 0));
  },

  async getRepairById(repairId) {
    const { data } = await apiClient.get(`/api/v1/repairs/${repairId}`);
    return mapManagerRepair(data);
  },

  async assignTechnician(repairId, { technicianId, note = '' }) {
    if (!technicianId) {
      throw new ApiServiceError('Select a technician to assign.', { status: 422 });
    }
    const numericTechId = Number(technicianId);
    const { data } = await apiClient.post(`/api/v1/repairs/${repairId}/assign`, {
      technician_id: Number.isNaN(numericTechId) ? technicianId : numericTechId,
      notes: note,
    });
    return mapManagerRepair(data);
  },

  async verifyRepair(repairId, { approved, notes = '' }) {
    if (!approved && !notes.trim()) {
      throw new ApiServiceError('Provide a rework reason when requesting rework.', { status: 422 });
    }
    const { data } = await apiClient.post(`/api/v1/repairs/${repairId}/verify`, {
      approved: Boolean(approved),
      notes: notes.trim(),
    });
    return mapManagerRepair(data);
  },
};
