import { apiClient } from './apiClient.js';
import { mapApproval, mapComplaint, mapRepair, unwrapItems } from './mappers.js';

export const repairService = {
  async getRepairs() {
    const { data } = await apiClient.get('/api/v1/repairs', {
      params: { page_size: 100 },
    });
    const repairs = unwrapItems(data).map(mapRepair);
    const techMap = new Map();
    repairs.forEach((r) => {
      if (r.technician && !techMap.has(r.technician.id)) {
        techMap.set(r.technician.id, r.technician);
      }
    });
    return {
      repairs,
      technicians: Array.from(techMap.values()),
    };
  },

  async getRepairById(repairId) {
    const { data } = await apiClient.get(`/api/v1/repairs/${repairId}`);
    const repair = mapRepair(data);
    const [cmpRes, aprRes] = await Promise.allSettled([
      repair.complaintId
        ? apiClient.get(`/api/v1/complaints/${repair.complaintId}`)
        : Promise.resolve({ data: null }),
      apiClient.get('/api/v1/approvals', {
        params: { property_id: repair.propertyId, page_size: 100 },
      }),
    ]);

    const approvals =
      aprRes.status === 'fulfilled' ? unwrapItems(aprRes.value.data).map(mapApproval) : [];
    const relatedApproval = approvals.find((a) => a.relatedRepairId === repair.id) || null;

    return {
      ...repair,
      complaint:
        cmpRes.status === 'fulfilled' && cmpRes.value.data
          ? mapComplaint(cmpRes.value.data)
          : null,
      relatedApproval,
    };
  },

  async acknowledgeVerification(repairId, note = '') {
    const { data } = await apiClient.post(`/api/v1/repairs/${repairId}/verify`, {
      approved: true,
      notes: note || 'Owner verification confirmed.',
    });
    return mapRepair(data);
  },
};
