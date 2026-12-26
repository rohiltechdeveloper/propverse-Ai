import { MANAGER_ALLOWED_ROLES, normalizeRole } from '../constants/domain.js';
import { ApiServiceError, apiClient, getAuthToken, setAuthToken } from './apiClient.js';
import {
  isOpenComplaintStatus,
  mapManagerApproval,
  mapManagerAsset,
  mapManagerComplaint,
  mapManagerNotification,
  mapManagerPassportRecord,
  mapManagerProperty,
  mapManagerRepair,
  mapManagerTechnician,
  mapManagerTenant,
  mapManagerUser,
  mapNotificationPreferencesFromApi,
  mapNotificationPreferencesToApi,
  unwrapItems,
} from './managerMappers.js';

export function isManagerAuthorizedRole(role) {
  return MANAGER_ALLOWED_ROLES.includes(normalizeRole(role));
}

function clearIfStaleDemoToken() {
  const token = getAuthToken();
  if (token && String(token).startsWith('demo-')) {
    setAuthToken(null);
    return null;
  }
  return token;
}

export const managerService = {
  async login({ email, password }) {
    if (!email || !password) {
      throw new ApiServiceError('Email and password are required.', { status: 400 });
    }
    const { data } = await apiClient.post('/api/v1/auth/login', { email, password });
    const role = normalizeRole(data?.user?.role);
    if (data?.access_token) setAuthToken(data.access_token);
    const prefs = await apiClient
      .get('/api/v1/notifications/preferences')
      .then((r) => r.data)
      .catch(() => null);
    const user = mapManagerUser({ ...data.user, role }, prefs);
    return { accessToken: data.access_token, user };
  },

  async registerManager({ name, email, phone, password, companyName, reraId, specialization, city }) {
    if (!name || !email || !password) {
      throw new ApiServiceError('Name, email, and password are required.', { status: 400 });
    }
    const { data } = await apiClient.post('/api/v1/auth/register-manager', {
      name: name.trim(),
      email: email.trim(),
      phone: phone?.trim() || null,
      password,
      company_name: companyName?.trim() || null,
      rera_id: reraId?.trim() || null,
      specialization: specialization?.trim() || null,
      city: city?.trim() || 'Dubai, UAE',
    });
    if (data?.access_token) setAuthToken(data.access_token);
    const user = mapManagerUser({ ...data.user, role: normalizeRole(data?.user?.role) });
    return { accessToken: data.access_token, user };
  },

  async getCurrentUser() {
    const token = clearIfStaleDemoToken();
    if (!token) return null;
    const { data } = await apiClient.get('/api/v1/auth/me');
    const prefs = await apiClient
      .get('/api/v1/notifications/preferences')
      .then((r) => r.data)
      .catch(() => null);
    return mapManagerUser({ ...data, role: normalizeRole(data?.role) }, prefs);
  },

  async logout() {
    try {
      await apiClient.post('/api/v1/auth/logout');
    } catch {
      // Always clear local token even if server session already expired
    }
    setAuthToken(null);
  },

  async updateProfile(payload) {
    const { data } = await apiClient.patch('/api/v1/auth/me', {
      name: payload.name,
      phone: payload.phone,
      company_name: payload.companyName,
      rera_id: payload.reraId,
      specialization: payload.specialization,
      certifications: payload.certifications,
      bio: payload.bio,
      city: payload.city,
      timezone: payload.timezone,
    });
    const prefs = await apiClient
      .get('/api/v1/notifications/preferences')
      .then((r) => r.data)
      .catch(() => null);
    return mapManagerUser({ ...data, role: normalizeRole(data?.role) }, prefs);
  },

  async updateNotificationPreferences(preferences) {
    const apiBody = mapNotificationPreferencesToApi(preferences);
    const { data } = await apiClient.patch('/api/v1/notifications/preferences', apiBody);
    return mapNotificationPreferencesFromApi(data);
  },

  async changePassword({ currentPassword, newPassword }) {
    if (!currentPassword || !newPassword) {
      throw new ApiServiceError('Current and new passwords are required.', { status: 400 });
    }
    const { data } = await apiClient.put('/api/v1/auth/change-password', {
      current_password: currentPassword,
      new_password: newPassword,
    });
    return { message: data?.message || 'Password updated successfully.' };
  },

  async getDashboardOverview() {
    const [dashRes, propsRes, complaintsRes, repairsRes, approvalsRes, tenantsRes, techsRes, aiRes] =
      await Promise.allSettled([
        apiClient.get('/api/v1/manager/dashboard'),
        apiClient.get('/api/v1/properties'),
        apiClient.get('/api/v1/complaints'),
        apiClient.get('/api/v1/repairs'),
        apiClient.get('/api/v1/approvals'),
        apiClient.get('/api/v1/manager/tenants'),
        apiClient.get('/api/v1/manager/technicians'),
        apiClient.get('/api/v1/ai-insights'),
      ]);

    const dash = dashRes.status === 'fulfilled' ? dashRes.value.data || {} : {};
    const properties = propsRes.status === 'fulfilled' ? unwrapItems(propsRes.value.data).map((p) => mapManagerProperty(p)) : [];
    const complaints = complaintsRes.status === 'fulfilled' ? unwrapItems(complaintsRes.value.data).map(mapManagerComplaint) : [];
    const repairs = repairsRes.status === 'fulfilled' ? unwrapItems(repairsRes.value.data).map(mapManagerRepair) : [];
    const approvals = approvalsRes.status === 'fulfilled' ? unwrapItems(approvalsRes.value.data).map(mapManagerApproval) : [];
    const tenants = tenantsRes.status === 'fulfilled' ? unwrapItems(tenantsRes.value.data).map(mapManagerTenant) : [];
    const technicians = techsRes.status === 'fulfilled' ? unwrapItems(techsRes.value.data).map(mapManagerTechnician) : [];
    const aiData = aiRes.status === 'fulfilled' ? aiRes.value.data || {} : {};

    const openComplaints = complaints.filter((c) => isOpenComplaintStatus(c.status));
    const criticalComplaints = openComplaints.filter((c) => c.tier === 'tier_1');
    const activeRepairs = repairs.filter((r) =>
      ['awaiting_assignment', 'assigned', 'accepted', 'in_progress', 'waiting_for_approval', 'rework_required'].includes(r.status)
    );
    const completedRepairs = repairs.filter((r) =>
      ['completed', 'awaiting_verification', 'verified'].includes(r.status)
    );

    const k = dash.kpis || {};
    const pendingApprovals = approvals.filter((a) => ['pending', 'more_info_requested'].includes(a.status));

    const recentActivity = [
      ...complaints.slice(0, 4).map((c) => ({
        id: `cmp-${c.id}`,
        type: 'complaint',
        title: `Complaint #${c.id}`,
        description: `${c.propertyName}: ${c.title}`,
        timestamp: c.submittedAt,
        route: `/manager/complaints/${c.id}`,
      })),
      ...pendingApprovals.slice(0, 3).map((a) => ({
        id: `apr-${a.id}`,
        type: 'approval',
        title: 'Owner approval requested',
        description: `${a.propertyName}: ${a.title}`,
        timestamp: a.submittedAt,
        route: '/manager/approvals',
      })),
    ]
      .sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp))
      .slice(0, 7);

    return {
      isSampleData: false,
      kpis: {
        totalProperties: Number(k.assigned_properties ?? properties.length),
        totalUnits: Number(k.total_units ?? properties.reduce((s, p) => s + p.totalUnits, 0)),
        activeTenants: Number(k.active_tenants ?? tenants.length),
        openComplaints: Number(k.open_complaints ?? openComplaints.length),
        criticalComplaints: Number(k.critical_complaints ?? criticalComplaints.length),
        activeRepairs: Number(k.active_repairs ?? activeRepairs.length),
        pendingApprovals: Number(k.pending_approvals ?? pendingApprovals.length),
        completedRepairs: completedRepairs.length,
      },
      properties,
      complaintOverview: {
        critical: complaints.filter((c) => c.tier === 'tier_1').length,
        urgent: complaints.filter((c) => c.tier === 'tier_2').length,
        routine: complaints.filter((c) => c.tier === 'tier_3').length,
        awaitingReview: complaints.filter((c) => ['submitted', 'ai_analyzed', 'under_review'].includes(c.status)).length,
        inProgress: complaints.filter((c) => ['technician_assigned', 'in_progress', 'awaiting_approval'].includes(c.status)).length,
        resolved: complaints.filter((c) => ['completed', 'verified'].includes(c.status)).length,
      },
      dailyOps: {
        newComplaints: complaints.filter((c) => ['submitted', 'under_review'].includes(c.status)).length,
        needingAssignment: repairs.filter((r) => r.status === 'awaiting_assignment').length,
        inProgress: repairs.filter((r) => r.status === 'in_progress').length,
        awaitingVerification: repairs.filter((r) => r.status === 'awaiting_verification').length,
      },
      technicians,
      pendingApprovals,
      aiInsightsPreview: {
        isSampleData: false,
        predictiveAlerts: unwrapItems(aiData.predictive_maintenance).map((p, idx) => ({
          id: String(p.id ?? idx),
          assetName: p.asset_name || 'Asset',
          propertyName: p.property_name || '',
          riskLevel: p.risk_level || 'medium',
          predictedIssue: p.predicted_issue || '',
        })),
        repeatedComplaints: unwrapItems(aiData.repeated_complaints).map((r, idx) => ({
          id: String(r.id ?? idx),
          issue: r.issue || '',
          frequency: r.frequency || '',
          propertyName: r.property_name || '',
          area: r.area || '',
        })),
      },
      recentActivity,
    };
  },

  async getNotifications() {
    const { data } = await apiClient.get('/api/v1/notifications');
    return unwrapItems(data).map(mapManagerNotification);
  },

  async markNotificationRead(id) {
    await apiClient.patch(`/api/v1/notifications/${id}/read`);
    return this.getNotifications();
  },

  async markAllNotificationsRead() {
    await apiClient.post('/api/v1/notifications/read-all');
    return this.getNotifications();
  },

  async getAiInsights() {
    const { data } = await apiClient.get('/api/v1/ai-insights');
    return {
      isSampleData: false,
      disclaimer:
        data?.disclaimer ||
        'Insights come live from the PROPVERSE AI backend engine. Run analysis per property to refresh predictions.',
      generatedAt: data?.generated_at || null,
      predictiveMaintenance: unwrapItems(data?.predictive_maintenance).map((p, idx) => ({
        id: String(p.id ?? idx),
        propertyId: String(p.property_id ?? ''),
        propertyName: p.property_name || '',
        assetName: p.asset_name || p.category || 'Building Asset',
        predictedIssue: p.predicted_issue || p.issue || '',
        riskLevel: p.risk_level || 'medium',
        recommendation: p.recommendation || '',
        confidenceScore: typeof p.confidence === 'number' ? p.confidence : null,
        dueDate: p.due_date || null,
      })),
      repeatedComplaints: unwrapItems(data?.repeated_complaints).map((r, idx) => ({
        id: String(r.id ?? idx),
        propertyId: String(r.property_id ?? ''),
        propertyName: r.property_name || '',
        area: r.area || r.unit_number || 'Multiple Units',
        issue: r.issue || '',
        frequency: r.frequency || `${r.count ?? 2} occurrences`,
        possibleCause: r.possible_cause || 'Recurring operational pattern detected from complaint logs.',
        recommendation: r.recommendation || 'Schedule preventive root-cause inspection.',
      })),
      propertyHealth: unwrapItems(data?.property_risks).map((p) => ({
        id: String(p.property_id ?? p.id),
        name: p.property_name || p.title || '',
        ownerName: p.owner_name || '',
        healthScore: Number(p.health_score ?? 0),
        riskLevel: p.risk_level || 'low',
        maintenanceStatus: p.maintenance_status || 'healthy',
      })),
      recommendations: unwrapItems(data?.recommendations).map((rec, idx) => ({
        id: String(rec.id ?? idx),
        propertyName: rec.property_name || '',
        priority: rec.priority || 'Medium',
        title: rec.title || '',
        description: rec.description || '',
      })),
    };
  },

  async runPropertyAiAnalysis(propertyId) {
    const { data } = await apiClient.post(
      `/api/v1/properties/${propertyId}/ai-insights/run`,
      {},
      { timeout: 60000 }
    );
    return data;
  },

  async getPropertyPassport(propertyId = 'all') {
    const { data: propsPayload } = await apiClient.get('/api/v1/properties');
    const properties = unwrapItems(propsPayload).map((p) => mapManagerProperty(p));
    const targets =
      propertyId && propertyId !== 'all'
        ? properties.filter((p) => String(p.id) === String(propertyId))
        : properties;

    const results = await Promise.all(
      targets.map(async (p) => {
        const [passRes, cmpRes] = await Promise.allSettled([
          apiClient.get(`/api/v1/properties/${p.id}/passport`),
          apiClient.get('/api/v1/complaints', { params: { property_id: p.id } }),
        ]);
        const passData = passRes.status === 'fulfilled' ? passRes.value.data || {} : {};
        const assets = unwrapItems(passData.assets).map(mapManagerAsset);
        const records = unwrapItems(passData.maintenance_records).map(mapManagerPassportRecord);
        const complaints = cmpRes.status === 'fulfilled' ? unwrapItems(cmpRes.value.data).map(mapManagerComplaint) : [];
        return { assets, records, complaints };
      })
    );

    return {
      properties,
      selectedProperty: propertyId !== 'all' ? targets[0] || null : null,
      assets: results.flatMap((r) => r.assets),
      records: results
        .flatMap((r) => r.records)
        .sort((a, b) => new Date(b.date || 0) - new Date(a.date || 0)),
      complaints: results.flatMap((r) => r.complaints),
    };
  },

  async getReports({ propertyId = 'all', tier = 'all', category = 'all', repairStatus = 'all', dateFrom = '', dateTo = '' } = {}) {
    const params = {
      ...(propertyId !== 'all' ? { property_id: propertyId } : {}),
      ...(tier !== 'all' ? { tier } : {}),
      ...(category !== 'all' ? { category } : {}),
      ...(repairStatus !== 'all' ? { status: repairStatus } : {}),
      ...(dateFrom ? { date_from: dateFrom } : {}),
      ...(dateTo ? { date_to: dateTo } : {}),
    };

    const [propsRes, cmpRes, repRes, trendsRes, techsRes, apprRes] = await Promise.allSettled([
      apiClient.get('/api/v1/properties'),
      apiClient.get('/api/v1/complaints', { params }),
      apiClient.get('/api/v1/repairs', { params }),
      apiClient.get('/api/v1/reports/maintenance-trends', { params }),
      apiClient.get('/api/v1/manager/technicians'),
      apiClient.get('/api/v1/approvals'),
    ]);

    const properties = propsRes.status === 'fulfilled' ? unwrapItems(propsRes.value.data).map((p) => mapManagerProperty(p)) : [];
    const complaints = cmpRes.status === 'fulfilled' ? unwrapItems(cmpRes.value.data).map(mapManagerComplaint) : [];
    const repairs = repRes.status === 'fulfilled' ? unwrapItems(repRes.value.data).map(mapManagerRepair) : [];
    const technicians = techsRes.status === 'fulfilled' ? unwrapItems(techsRes.value.data).map(mapManagerTechnician) : [];
    const approvals = apprRes.status === 'fulfilled' ? unwrapItems(apprRes.value.data).map(mapManagerApproval) : [];
    const trendsPayload = trendsRes.status === 'fulfilled' ? trendsRes.value.data : [];
    const rawTrends = Array.isArray(trendsPayload) ? trendsPayload : trendsPayload?.series || trendsPayload?.items || [];

    const monthlyTrends = rawTrends.map((m) => ({
      month: m.month || m.label || '',
      critical: Number(m.critical ?? 0),
      urgent: Number(m.urgent ?? 0),
      routine: Number(m.routine ?? 0),
      preventive: Number(m.preventive ?? 0),
      reactive: Number(m.reactive ?? 0),
      avgResolutionHours: Number(m.avg_resolution_hours ?? 0),
    }));

    return {
      isSampleData: false,
      properties,
      complaints,
      repairs,
      monthlyTrends,
      repeatedComplaints: [],
      technicianPerformance: technicians,
      managerActivity: {
        complaintsReviewed: complaints.filter((c) => c.status !== 'submitted').length,
        repairsDispatched: repairs.filter((r) => Boolean(r.assignedTechnicianId)).length,
        approvalsSubmitted: approvals.length,
        verificationsCompleted: repairs.filter((r) => r.status === 'verified').length,
      },
    };
  },
};
