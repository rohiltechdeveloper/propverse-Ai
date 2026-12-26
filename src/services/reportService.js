import { apiClient } from './apiClient.js';
import {
  mapComplaint,
  mapManager,
  mapManagerAssignment,
  mapNotification,
  mapOwnerDashboard,
  mapProperty,
  mapRepair,
  unwrapItems,
} from './mappers.js';

export const reportService = {
  async getDashboardOverview() {
    const { data } = await apiClient.get('/api/v1/owner/dashboard');
    return mapOwnerDashboard(data);
  },

  async getMaintenanceReports({ propertyId = 'all', dateFrom = '', dateTo = '' } = {}) {
    const params = {
      property_id: propertyId !== 'all' ? propertyId : undefined,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
    };

    const [
      propsRes,
      complaintsRes,
      repairsRes,
      healthRes,
      cmpRepRes,
      trendsRes,
      perfRes,
      mgrsRes,
      asgRes,
    ] = await Promise.allSettled([
      apiClient.get('/api/v1/properties', { params: { page_size: 100 } }),
      apiClient.get('/api/v1/complaints', { params: { ...params, page_size: 100 } }),
      apiClient.get('/api/v1/repairs', { params: { property_id: params.property_id, page_size: 100 } }),
      apiClient.get('/api/v1/reports/property-health', { params: { property_id: params.property_id } }),
      apiClient.get('/api/v1/reports/complaints', { params }),
      apiClient.get('/api/v1/reports/maintenance-trends', { params }),
      apiClient.get('/api/v1/reports/repair-performance', { params }),
      apiClient.get('/api/v1/owner/managers'),
      apiClient.get('/api/v1/manager-assignments', { params: { include_history: true, page_size: 200 } }),
    ]);

    const properties =
      propsRes.status === 'fulfilled'
        ? unwrapItems(propsRes.value.data).map((p) => mapProperty(p))
        : [];
    const complaints =
      complaintsRes.status === 'fulfilled'
        ? unwrapItems(complaintsRes.value.data).map(mapComplaint)
        : [];
    const repairs =
      repairsRes.status === 'fulfilled'
        ? unwrapItems(repairsRes.value.data).map(mapRepair)
        : [];

    const propertyHealth =
      healthRes.status === 'fulfilled'
        ? unwrapItems(healthRes.value.data?.properties).map((p) => ({
            id: String(p.property_id),
            name: p.property_name || '',
            district: properties.find((x) => x.id === String(p.property_id))?.district || '',
            healthScore: Number(p.health_score ?? 100),
            riskLevel: p.risk_level || 'low',
            openComplaints: Number(p.open_complaints ?? 0),
          }))
        : [];

    const repeatedComplaints =
      cmpRepRes.status === 'fulfilled'
        ? unwrapItems(cmpRepRes.value.data?.repeated_patterns).map((r, idx) => ({
            id: `rpt-${r.property_id}-${idx}`,
            propertyId: String(r.property_id),
            propertyName: r.property_name || '',
            unitOrArea: r.category || 'General',
            issue: `Repeated ${r.category || 'maintenance'} complaints`,
            frequency: `${r.count} complaints`,
          }))
        : [];

    const monthlyActivity =
      trendsRes.status === 'fulfilled'
        ? unwrapItems(trendsRes.value.data?.months).map((m) => ({
            ...m,
            pending: Number(m.pending || 0),
          }))
        : [];

    const perfData = perfRes.status === 'fulfilled' ? perfRes.value.data : {};
    const assignments =
      asgRes.status === 'fulfilled'
        ? unwrapItems(asgRes.value.data).map(mapManagerAssignment)
        : [];
    const managerActivity =
      mgrsRes.status === 'fulfilled'
        ? unwrapItems(mgrsRes.value.data).map((rawMgr) => {
            const m = mapManager(rawMgr, assignments);
            const perfRow = unwrapItems(perfData?.manager_activity).find(
              (x) => String(x.manager_id) === m.id
            );
            return {
              id: m.id,
              name: m.name,
              company: m.company,
              status: m.status,
              assignedPropertiesCount: perfRow?.managed_properties_count ?? m.activePropertyIds.length,
              complaintsProcessed30d: m.activityMetrics.complaintsProcessed30d,
              repairsCoordinated30d: perfRow?.repairs_total ?? m.activityMetrics.repairsCoordinated30d,
              verificationsCompleted30d: perfRow?.repairs_verified ?? m.activityMetrics.verificationsCompleted30d,
              avgResponseHours: m.activityMetrics.avgResponseHours,
            };
          })
        : [];

    const records = monthlyActivity.flatMap((m) => [
      ...Array.from({ length: Number(m.preventive || 0) }, () => ({ recordType: 'Preventive' })),
      ...Array.from({ length: Number(m.reactive || 0) }, () => ({ recordType: 'Corrective' })),
    ]);

    return {
      isSampleData: false,
      properties,
      complaints,
      repairs,
      records,
      monthlyActivity,
      propertyHealth,
      repeatedComplaints,
      managerActivity,
    };
  },

  async getNotifications() {
    const { data } = await apiClient.get('/api/v1/notifications', {
      params: { page_size: 50 },
    });
    return unwrapItems(data).map(mapNotification);
  },

  async markNotificationRead(id) {
    const { data } = await apiClient.patch(`/api/v1/notifications/${id}/read`);
    return mapNotification(data);
  },

  async markAllNotificationsRead() {
    const { data } = await apiClient.post('/api/v1/notifications/read-all');
    return data;
  },
};
