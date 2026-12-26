import { apiClient } from './apiClient.js';
import {
  mapManagerAsset,
  mapManagerComplaint,
  mapManagerDocument,
  mapManagerPassportRecord,
  mapManagerProperty,
  mapManagerTenant,
  mapManagerUnit,
  unwrapItems,
} from './managerMappers.js';

export const managerPropertyService = {
  async getAssignedProperties() {
    const { data } = await apiClient.get('/api/v1/properties');
    return unwrapItems(data).map((p) => mapManagerProperty(p));
  },

  async getPropertyById(propertyId) {
    const [propRes, unitsRes, cmpRes, passRes, docsRes, tenantsRes] = await Promise.allSettled([
      apiClient.get(`/api/v1/properties/${propertyId}`),
      apiClient.get(`/api/v1/properties/${propertyId}/units`),
      apiClient.get('/api/v1/complaints', { params: { property_id: propertyId } }),
      apiClient.get(`/api/v1/properties/${propertyId}/passport`),
      apiClient.get(`/api/v1/properties/${propertyId}/documents`),
      apiClient.get('/api/v1/manager/tenants'),
    ]);

    if (propRes.status === 'rejected') {
      throw propRes.reason;
    }

    const passData = passRes.status === 'fulfilled' ? passRes.value.data || {} : {};
    const tenants =
      tenantsRes.status === 'fulfilled'
        ? unwrapItems(tenantsRes.value.data)
            .map(mapManagerTenant)
            .filter((t) => String(t.propertyId) === String(propertyId))
        : [];

    return mapManagerProperty(propRes.value.data, {
      units: unitsRes.status === 'fulfilled' ? unwrapItems(unitsRes.value.data).map(mapManagerUnit) : [],
      tenants,
      complaints: cmpRes.status === 'fulfilled' ? unwrapItems(cmpRes.value.data).map(mapManagerComplaint) : [],
      assets: unwrapItems(passData.assets).map(mapManagerAsset),
      maintenanceHistory: unwrapItems(passData.maintenance_records).map(mapManagerPassportRecord),
      documents: docsRes.status === 'fulfilled' ? unwrapItems(docsRes.value.data).map(mapManagerDocument) : [],
    });
  },

  async updateOperationalDetails(propertyId, { maintenanceStatus, summary, amcStatus }) {
    const statusMap = {
      Healthy: 'healthy',
      Watchlist: 'watchlist',
      'Attention Required': 'attention_required',
    };
    const { data } = await apiClient.patch(`/api/v1/properties/${propertyId}`, {
      ...(maintenanceStatus ? { maintenance_status: statusMap[maintenanceStatus] || maintenanceStatus.toLowerCase() } : {}),
      ...(summary !== undefined ? { summary } : {}),
      ...(amcStatus !== undefined ? { amc_status: amcStatus } : {}),
    });
    return mapManagerProperty(data);
  },

  async getUnits() {
    const { data } = await apiClient.get('/api/v1/manager/units');
    return unwrapItems(data).map(mapManagerUnit);
  },

  async getTenants() {
    const { data } = await apiClient.get('/api/v1/manager/tenants');
    return unwrapItems(data).map(mapManagerTenant);
  },

  async createTenant({ name, email, phone, password, propertyId, unitId, moveInDate }) {
    const { data } = await apiClient.post('/api/v1/tenants', {
      name: name.trim(),
      email: email.trim(),
      phone: phone?.trim() || null,
      password: password?.trim() ? password : null,
      property_id: Number(propertyId),
      unit_id: unitId ? Number(unitId) : null,
      move_in_date: moveInDate || null,
    });
    return data;
  },

  async getInvitations() {
    const { data } = await apiClient.get('/api/v1/manager-assignments', {
      params: { status: 'invited', include_history: false, page_size: 100 },
    });
    return unwrapItems(data).map((r) => ({
      id: String(r.id),
      propertyId: String(r.property_id),
      propertyName: r.property_name || `Property #${r.property_id}`,
      ownerName: r.owner_name || 'Property Owner',
      status: r.status,
      assignedAt: r.assigned_at || '',
      notes: r.notes || '',
    }));
  },

  async respondToInvitation(assignmentId, status) {
    const { data } = await apiClient.patch(`/api/v1/manager-assignments/${assignmentId}`, {
      status,
    });
    return data;
  },
};
