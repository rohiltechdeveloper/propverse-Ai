/**
 * Normalization mappers between PROPVERSE AI FastAPI `/api/v1` (snake_case +
 * paginated `{ items, pagination }`) and Property Owner UI models (camelCase +
 * string IDs). Never fabricates AI predictions or financial metrics.
 */

import { createPropertyArtworkDataUri } from '../utils/visualPlaceholders.js';

const OPEN_COMPLAINT_STATUSES = new Set([
  'submitted',
  'ai_analyzed',
  'awaiting_approval',
  'approved',
  'technician_assigned',
  'in_progress',
]);

function asStr(value, fallback = '') {
  if (value === null || value === undefined) return fallback;
  return String(value);
}

function asArray(payload) {
  if (Array.isArray(payload)) return payload;
  if (payload && Array.isArray(payload.items)) return payload.items;
  return [];
}

function getInitials(name = 'PO') {
  const parts = String(name).trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return 'PO';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
}

function getHealthStatus(score) {
  if (score >= 85) return 'Healthy';
  if (score >= 70) return 'Attention Required';
  return 'At Risk';
}

function getOccupancyStatus(totalUnits, occupiedUnits) {
  if (!totalUnits) return 'No Units Listed';
  const ratio = occupiedUnits / totalUnits;
  if (ratio >= 1) return 'Full Occupancy';
  if (ratio >= 0.85) return 'High Occupancy';
  return 'Partial Vacancy';
}

function getPropertyVariant(propertyType = '') {
  const lower = String(propertyType).toLowerCase();
  if (lower.includes('villa')) return 'villa';
  if (lower.includes('townhouse')) return 'townhouse';
  if (lower.includes('commercial') || lower.includes('office')) return 'commercial';
  return 'tower';
}

function getPropertyAccent(riskLevel = 'low') {
  if (riskLevel === 'high') return '#DC2626';
  if (riskLevel === 'medium') return '#F59E0B';
  return '#2563EB';
}

function mapTitleCase(value = '') {
  const cleaned = String(value).replace(/_/g, ' ').trim();
  if (!cleaned) return '';
  return cleaned.replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function unwrapItems(payload) {
  return asArray(payload);
}

export function mapUser(raw, prefs = null) {
  if (!raw) return null;
  const name = raw.name || 'Property Owner';
  const role = raw.role || 'property_owner';
  const notificationPreferences = prefs
    ? {
        criticalSmsAlerts: Boolean(prefs.critical_sms_alerts),
        approvalEmailAlerts: Boolean(prefs.approval_email_alerts),
        weeklyDigest: Boolean(prefs.weekly_digest),
        aiPredictiveAlerts: Boolean(prefs.ai_predictive_alerts),
        repairCompletionAlerts: Boolean(prefs.repair_completion_alerts),
        managerActivityAlerts: Boolean(prefs.manager_activity_alerts),
      }
    : raw.notificationPreferences || {
        criticalSmsAlerts: true,
        approvalEmailAlerts: true,
        weeklyDigest: true,
        aiPredictiveAlerts: true,
        repairCompletionAlerts: true,
        managerActivityAlerts: true,
      };

  return {
    id: asStr(raw.id),
    name,
    email: raw.email || '',
    phone: raw.phone || '',
    role,
    legacyRole: raw.legacy_role || role,
    roleLabel: role === 'property_owner' ? 'Property Owner' : mapTitleCase(role),
    companyName: raw.company_name || '',
    reraOwnerId: raw.rera_id || '',
    city: raw.city || 'Dubai, UAE',
    timezone: raw.timezone || 'Asia/Dubai',
    avatarInitials: getInitials(name),
    approvalThresholdAed: Number(raw.approval_threshold_aed ?? 5000),
    isActive: raw.is_active !== false,
    notificationPreferences,
  };
}

export function mapNotificationPreferencesToApi(prefs = {}) {
  const map = {
    criticalSmsAlerts: 'critical_sms_alerts',
    approvalEmailAlerts: 'approval_email_alerts',
    weeklyDigest: 'weekly_digest',
    aiPredictiveAlerts: 'ai_predictive_alerts',
    repairCompletionAlerts: 'repair_completion_alerts',
    managerActivityAlerts: 'manager_activity_alerts',
  };
  const body = {};
  Object.entries(map).forEach(([uiKey, apiKey]) => {
    if (prefs[uiKey] !== undefined) {
      body[apiKey] = Boolean(prefs[uiKey]);
    }
  });
  return body;
}

export function mapNotificationPreferencesFromApi(raw = {}) {
  return {
    criticalSmsAlerts: Boolean(raw.critical_sms_alerts ?? true),
    approvalEmailAlerts: Boolean(raw.approval_email_alerts ?? true),
    weeklyDigest: Boolean(raw.weekly_digest ?? true),
    aiPredictiveAlerts: Boolean(raw.ai_predictive_alerts ?? true),
    repairCompletionAlerts: Boolean(raw.repair_completion_alerts ?? true),
    managerActivityAlerts: Boolean(raw.manager_activity_alerts ?? true),
  };
}

export function mapProperty(raw, extra = {}) {
  if (!raw) return null;
  const totalUnits = Number(raw.total_units ?? 0);
  const occupiedUnits = Number(raw.occupied_units ?? 0);
  const vacantUnits = Number(raw.vacant_units ?? Math.max(0, totalUnits - occupiedUnits));
  const healthScore = Number(raw.health_score ?? 100);
  const riskLevel = raw.risk_level || 'low';
  const name = raw.title || raw.name || 'Unnamed Property';
  const propertyType = raw.property_type || 'Residential Tower';

  return {
    id: asStr(raw.id),
    ownerId: asStr(raw.owner_id),
    ownerName: raw.owner_name || '',
    name,
    address: raw.address || '',
    district: raw.district || raw.area || 'Dubai',
    propertyType,
    status: mapTitleCase(raw.status || 'Active'),
    occupancyStatus: getOccupancyStatus(totalUnits, occupiedUnits),
    totalUnits,
    occupiedUnits,
    vacantUnits,
    floors: Number(raw.floors ?? 0),
    ownershipScope: raw.ownership_scope || 'full_building',
    yearBuilt: raw.year_built ?? null,
    totalAreaSqFt: raw.total_area_sqft ?? null,
    makaniNumber: raw.makani_number || 'Pending',
    titleDeedNumber: raw.title_deed_number || '',
    masterCommunity: raw.master_community || '',
    chillerProvider: raw.cooling_system || 'Not Specified',
    dewaPremiseNumber: raw.dewa_premise_number || '',
    amcStatus: raw.amc_status || 'Not Specified',
    amcExpiryDate: raw.amc_expiry_date || '',
    securityDeskPhone: raw.security_desk_phone || '',
    emergencyAccessNotes: raw.emergency_access_notes || '',
    maintenanceStatus: raw.maintenance_status || 'healthy',
    healthScore,
    healthStatus: getHealthStatus(healthScore),
    riskLevel,
    summary: raw.summary || '',
    openComplaintsCount: Number(raw.open_complaints_count ?? 0),
    criticalComplaintsCount: Number(raw.critical_complaints_count ?? 0),
    assignedManager: raw.active_manager
      ? {
          id: asStr(raw.active_manager.id),
          name: raw.active_manager.name || 'Assigned Manager',
          email: raw.active_manager.email || '',
        }
      : null,
    imageUrl: createPropertyArtworkDataUri({
      title: name,
      variant: getPropertyVariant(propertyType),
      accent: getPropertyAccent(riskLevel),
    }),
    documents: extra.documents || [],
    units: extra.units || [],
    complaints: extra.complaints || [],
    assets: extra.assets || [],
    maintenanceHistory: extra.maintenanceHistory || [],
    managerHistory: extra.managerHistory || [],
    unitsCountListed: extra.units ? extra.units.length : totalUnits,
    assetsCount: extra.assets ? extra.assets.length : 0,
  };
}

export function mapUnit(raw) {
  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    unitNumber: raw.unit_number || '',
    floor: raw.floor ?? '',
    unitType: raw.unit_type || 'Unit',
    condition: mapTitleCase(raw.condition || 'good'),
    occupied: Boolean(raw.occupied),
    status: raw.occupied ? 'Occupied' : 'Vacant',
    tenantName: raw.tenant_display_name || raw.tenant_name || null,
    activeComplaintsCount: Number(raw.active_complaints_count ?? 0),
  };
}

export function mapManager(raw, ownerAssignments = []) {
  const managerId = asStr(raw.id);
  const activeProps = ownerAssignments.filter(
    (a) => a.managerId === managerId && a.status === 'active'
  );
  const pendingProps = ownerAssignments.filter(
    (a) => a.managerId === managerId && a.status === 'invited'
  );
  const metrics = raw.activity_metrics || {};

  return {
    id: managerId,
    name: raw.name || '',
    email: raw.email || '',
    phone: raw.phone || '',
    company: raw.company_name || raw.company || 'Independent Management',
    specialization: raw.specialization || 'General Property Operations',
    certifications: raw.certifications || 'Not Provided',
    status: raw.status || (activeProps.length ? 'active' : 'inactive'),
    otherOwnersCount: Number(raw.other_owners_count ?? 0),
    managedYears: Number(raw.managed_years ?? 0),
    bio: raw.bio || '',
    activePropertyIds: activeProps.map((a) => a.propertyId),
    activePropertyNames: activeProps.map((a) => a.propertyName),
    pendingPropertyCount: pendingProps.length,
    activityMetrics: {
      complaintsProcessed30d: Number(metrics.complaints_30d ?? 0),
      repairsCoordinated30d: Number(metrics.repairs_30d ?? metrics.complaints_30d ?? 0),
      avgResponseHours: Number(metrics.avg_response_hours ?? 0),
      verificationsCompleted30d: Number(metrics.verifications_30d ?? 0),
    },
  };
}

export function mapManagerAssignment(raw) {
  return {
    id: asStr(raw.id),
    ownerId: asStr(raw.owner_id),
    propertyId: asStr(raw.property_id),
    propertyName: raw.property_name || '',
    managerId: asStr(raw.manager_id),
    managerName: raw.manager_name || '',
    managerEmail: raw.manager_email || '',
    status: raw.status || 'active',
    assignedAt: raw.assigned_at || '',
    respondedAt: raw.responded_at || null,
    endedAt: raw.ended_at || null,
    notes: raw.notes || '',
    endReason: raw.end_reason || null,
  };
}

export function mapComplaint(raw) {
  const ai = raw.ai_assessment || null;
  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    propertyName: raw.property_name || '',
    unitId: raw.unit_id !== null && raw.unit_id !== undefined ? asStr(raw.unit_id) : null,
    unitNumber: raw.unit_number || 'Common Area',
    title: raw.title || '',
    description: raw.description || '',
    category: raw.category || 'General',
    serviceType: raw.service_type || 'general',
    priority: raw.priority || 'normal',
    tier: raw.tier || 'tier_3',
    severity: raw.severity || (raw.tier === 'tier_1' ? 'critical' : raw.tier === 'tier_2' ? 'urgent' : 'routine'),
    isEmergency: Boolean(raw.is_emergency),
    safetyLocked: Boolean(raw.safety_locked),
    status: raw.status || 'submitted',
    bookingStatus: raw.booking_status || 'open',
    submittedAt: raw.created_at || new Date().toISOString(),
    tenantName: raw.tenant?.name || 'Resident',
    tenantEmail: raw.tenant?.email || '',
    tenantPhone: raw.tenant?.phone || '',
    assignedTechnicianId: raw.assigned_technician ? asStr(raw.assigned_technician.id) : null,
    assignedTechnicianName: raw.assigned_technician?.name || null,
    assignedTechnicianPhone: raw.assigned_technician?.phone || null,
    repairId: raw.repair_job_id !== null && raw.repair_job_id !== undefined ? asStr(raw.repair_job_id) : null,
    aiStatus: raw.ai_status || (ai ? 'analyzed' : 'pending'),
    aiAssessment: ai
      ? {
          tier: raw.tier || 'tier_3',
          severity: ai.ai_severity || raw.severity || null,
          emergencyDecision: Boolean(ai.is_emergency),
          recommendedAction: ai.recommended_action || null,
          safetyInstructions: ai.immediate_safety_guidance || null,
          confidenceScore: typeof ai.confidence === 'number' ? ai.confidence : null,
          isRuleBased: Boolean(ai.safety_floor_applied),
        }
      : null,
    visualInspection: raw.visual_inspection || null,
    attachments: Array.isArray(raw.evidence_images) ? raw.evidence_images : [],
    notes: Array.isArray(raw.notes) ? raw.notes : [],
    repair: raw.repair_job ? mapRepair(raw.repair_job) : null,
    approval:
      Array.isArray(raw.approvals) && raw.approvals.length > 0
        ? mapApproval(raw.approvals[0])
        : null,
    approvals: Array.isArray(raw.approvals) ? raw.approvals.map(mapApproval) : [],
    technician: raw.assigned_technician
      ? {
          id: asStr(raw.assigned_technician.id),
          name: raw.assigned_technician.name || '',
          phone: raw.assigned_technician.phone || '',
        }
      : null,
    ownerReview: {
      safetyLocked: Boolean(raw.safety_locked),
      ownerDecisionNote: '',
    },
    verificationResult:
      raw.repair_job?.status === 'verified'
        ? {
            status: 'Verified Complete',
            notes: raw.repair_job?.technician_notes || 'Verified repair logged to Property Passport.',
            verifiedAt: raw.repair_job?.verified_at || null,
          }
        : null,
  };
}

export function mapRepair(raw) {
  const statusProgressMap = {
    awaiting_assignment: 10,
    assigned: 25,
    accepted: 35,
    in_progress: 60,
    waiting_for_approval: 50,
    rework_required: 45,
    completed: 85,
    awaiting_verification: 90,
    verified: 100,
    cancelled: 0,
  };
  const timeline = Array.isArray(raw.timeline)
    ? raw.timeline.map((evt) => ({
        stage: evt.to_status,
        label: mapTitleCase(evt.to_status),
        note: evt.note || '',
        timestamp: evt.created_at || '',
        actor: evt.actor_role ? mapTitleCase(evt.actor_role) : 'System',
      }))
    : [];

  const startIso = raw.started_at || raw.scheduled_at || raw.created_at || '';

  return {
    id: asStr(raw.id),
    complaintId: asStr(raw.booking_id),
    propertyId: asStr(raw.property_id),
    propertyName: raw.property_name || '',
    unitId: raw.unit_id !== null && raw.unit_id !== undefined ? asStr(raw.unit_id) : null,
    unitNumber: raw.unit_number || 'Common Area',
    title: raw.title || '',
    description: raw.description || '',
    priority: raw.priority || 'tier_3',
    status: raw.status || 'awaiting_assignment',
    progressPercent: statusProgressMap[raw.status] ?? 20,
    technicianId: raw.technician ? asStr(raw.technician.id) : null,
    technicianName: raw.technician?.name || null,
    technicianPhone: raw.technician?.phone || null,
    technician: raw.technician
      ? {
          id: asStr(raw.technician.id),
          name: raw.technician.name || '',
          phone: raw.technician.phone || '',
        }
      : null,
    estimatedCost: raw.estimated_cost_aed !== null && raw.estimated_cost_aed !== undefined
      ? Number(raw.estimated_cost_aed)
      : 0,
    actualCost: raw.actual_cost_aed !== null && raw.actual_cost_aed !== undefined
      ? Number(raw.actual_cost_aed)
      : null,
    technicianNotes: raw.technician_notes || '',
    reworkCount: Number(raw.rework_count ?? 0),
    startDate: startIso ? String(startIso).slice(0, 10) : '',
    startedAt: raw.started_at || null,
    completedAt: raw.completed_at || null,
    verifiedAt: raw.verified_at || null,
    verificationStatus:
      raw.status === 'verified'
        ? 'Verified Complete'
        : raw.status === 'awaiting_verification'
          ? 'Awaiting Verification'
          : raw.status === 'rework_required'
            ? 'Rework Requested'
            : mapTitleCase(raw.status || 'Pending'),
    timeline,
    assignmentHistory: Array.isArray(raw.assignment_history) ? raw.assignment_history : [],
    beforeImages: [],
    afterImages: [],
    evidenceMetadata: Array.isArray(raw.evidence_images) ? raw.evidence_images : [],
    visualInspection: raw.visual_inspection || null,
    checklist: [],
  };
}

export function mapApproval(raw) {
  const history = Array.isArray(raw.events)
    ? raw.events.map((ev) => ({
        action: mapTitleCase(ev.event_type),
        actor: ev.actor_role ? mapTitleCase(ev.actor_role) : 'User',
        timestamp: ev.created_at || '',
        comment: ev.comment || '',
      }))
    : [];

  return {
    id: asStr(raw.id),
    ownerId: asStr(raw.owner_id),
    propertyId: asStr(raw.property_id),
    propertyName: raw.property_name || '',
    relatedComplaintId: raw.booking_id !== null && raw.booking_id !== undefined ? asStr(raw.booking_id) : '',
    relatedRepairId: raw.repair_job_id !== null && raw.repair_job_id !== undefined ? asStr(raw.repair_job_id) : '',
    requestType: raw.request_type || 'major_repair_approval',
    priority: raw.priority || 'tier_2',
    title: raw.title || '',
    description: raw.description || '',
    requestedBy: raw.requested_by_name || 'Property Manager',
    estimatedAmount:
      raw.estimated_amount_aed !== null && raw.estimated_amount_aed !== undefined
        ? Number(raw.estimated_amount_aed)
        : 0,
    isEmergencyPostReview: Boolean(raw.is_emergency_post_review),
    technicianNotes: raw.technician_notes || '',
    aiRecommendation: raw.ai_recommendation || '',
    status: raw.status || 'pending',
    decisionComment: raw.decision_comment || '',
    decidedAt: raw.decided_at || null,
    requestedAt: raw.created_at || '',
    documents: [],
    history,
  };
}

export function mapAsset(raw) {
  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    unitId: raw.unit_id !== null && raw.unit_id !== undefined ? asStr(raw.unit_id) : null,
    name: raw.name || '',
    category: raw.category || 'Other',
    manufacturer: raw.manufacturer || '',
    model: raw.model || '',
    serialNumber: raw.serial_number || '',
    installationDate: raw.installation_date || '',
    warrantyExpiry: raw.warranty_expiry || '',
    warrantyProvider: raw.warranty_provider || '',
    lastMaintenanceDate: raw.last_maintenance_date || '',
    condition: mapTitleCase(raw.condition || 'good'),
    notes: raw.notes || '',
  };
}

export function mapPassportRecord(raw, assetNameMap = {}) {
  const assetId = raw.asset_id !== null && raw.asset_id !== undefined ? asStr(raw.asset_id) : '';
  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    assetId,
    assetName: assetNameMap[assetId] || (assetId ? `Asset #${assetId}` : 'Building / General'),
    recordType: mapTitleCase(raw.record_type || 'corrective'),
    complaintCategory: raw.category || 'General',
    title: raw.title || '',
    notes: raw.description || '',
    performedBy: raw.performed_by || 'Assigned Team',
    date: raw.performed_at ? String(raw.performed_at).slice(0, 10) : '',
    verificationStatus: raw.verification_status ? mapTitleCase(raw.verification_status) : 'N/A',
  };
}

export function mapDocument(raw, propertyName = '') {
  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    propertyName,
    name: raw.title || raw.filename || 'Document',
    filename: raw.filename || '',
    type: raw.doc_type || 'Other',
    updatedAt: raw.created_at ? String(raw.created_at).slice(0, 10) : '',
    expiresAt: raw.expires_at || null,
    size: raw.size_bytes ? `${(Number(raw.size_bytes) / (1024 * 1024)).toFixed(1)} MB` : '—',
  };
}

function resolveNotificationRoute(entityType, entityId) {
  if (!entityType) return '/owner/dashboard';
  const eid = entityId ? asStr(entityId) : '';
  if (entityType === 'complaint' && eid) return `/owner/complaints/${eid}`;
  if (entityType === 'repair' && eid) return `/owner/repairs/${eid}`;
  if (entityType === 'approval') return eid ? `/owner/approvals?selected=${eid}` : '/owner/approvals';
  if (entityType === 'property' && eid) return `/owner/properties/${eid}`;
  if (entityType === 'assignment') return '/owner/managers';
  return '/owner/notifications';
}

export function mapNotification(raw) {
  return {
    id: asStr(raw.id),
    title: raw.title || '',
    message: raw.message || '',
    type: raw.type || 'info',
    read: Boolean(raw.read ?? raw.is_read),
    timestamp: raw.created_at || new Date().toISOString(),
    route: resolveNotificationRoute(raw.entity_type, raw.entity_id),
  };
}

export function mapOwnerDashboard(raw) {
  const k = raw?.kpis || {};
  const totalUnits = Number(k.total_units ?? 0);
  const occupiedUnits = Number(k.occupied_units ?? 0);
  const healthScore = Number(k.average_health_score ?? 0);
  const tiers = raw?.complaints_by_tier || {};

  const recentComplaints = asArray(raw?.recent_complaints).map((c) => ({
    id: asStr(c.id),
    propertyId: asStr(c.property_id),
    propertyName: c.property_name || '',
    title: c.title || '',
    tier: c.tier || 'tier_3',
    status: c.status || 'submitted',
    submittedAt: c.created_at || new Date().toISOString(),
  }));

  const pendingApprovals = asArray(raw?.pending_approvals).map((a) => ({
    id: asStr(a.id),
    propertyId: asStr(a.property_id),
    propertyName: a.property_name || '',
    title: a.title || '',
    requestType: a.request_type || 'major_repair_approval',
    priority: a.priority || 'tier_2',
    estimatedAmount: a.estimated_amount_aed !== null && a.estimated_amount_aed !== undefined
      ? Number(a.estimated_amount_aed)
      : 0,
    isEmergencyPostReview: Boolean(a.is_emergency_post_review),
    status: a.status || 'pending',
    requestedAt: a.created_at || '',
  }));

  const attentionAssets = asArray(raw?.attention_assets).map((a) => ({
    id: asStr(a.id),
    propertyId: asStr(a.property_id),
    propertyName: a.property_name || '',
    assetName: a.name || '',
    predictedIssue: `Asset marked "${mapTitleCase(a.condition)}" — schedule inspection`,
    riskLevel: a.condition === 'critical' ? 'high' : 'medium',
    dueDate: a.warranty_expiry || null,
  }));

  const recentActivity = [
    ...recentComplaints.slice(0, 3).map((c) => ({
      id: `cmp-${c.id}`,
      type: 'complaint_submitted',
      title: 'Complaint logged',
      description: `${c.propertyName}: ${c.title}`,
      timestamp: c.submittedAt,
      route: `/owner/complaints/${c.id}`,
    })),
    ...pendingApprovals.slice(0, 3).map((a) => ({
      id: `apr-${a.id}`,
      type: 'approval_requested',
      title: 'Approval requested',
      description: `${a.propertyName}: ${a.title}`,
      timestamp: a.requestedAt,
      route: `/owner/approvals?selected=${a.id}`,
    })),
  ]
    .sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp))
    .slice(0, 6);

  return {
    kpis: {
      totalProperties: Number(k.total_properties ?? 0),
      totalUnits,
      occupiedUnits,
      vacantUnits: Number(k.vacant_units ?? Math.max(0, totalUnits - occupiedUnits)),
      occupancyRate: totalUnits ? Math.round((occupiedUnits / totalUnits) * 100) : 0,
      activeManagers: Number(k.active_managers ?? 0),
      openComplaints: Number(k.open_complaints ?? 0),
      criticalComplaints: Number(k.critical_complaints ?? 0),
      pendingApprovals: Number(k.pending_approvals ?? 0),
      activeRepairs: Number(k.active_repairs ?? 0),
      maintenanceHealthScore: healthScore,
      maintenanceHealthStatus: getHealthStatus(healthScore),
    },
    tierDistribution: [
      { tier: 'tier_1', name: 'Tier 1 — Critical', count: Number(tiers.tier_1 ?? 0), color: '#DC2626' },
      { tier: 'tier_2', name: 'Tier 2 — Urgent', count: Number(tiers.tier_2 ?? 0), color: '#F59E0B' },
      { tier: 'tier_3', name: 'Tier 3 — Routine', count: Number(tiers.tier_3 ?? 0), color: '#16A34A' },
    ],
    monthlyActivity: asArray(raw?.maintenance_activity),
    propertyHealthOverview: asArray(raw?.properties_preview).map((p) => ({
      id: asStr(p.id),
      name: p.title || '',
      healthScore: Number(p.health_score ?? 100),
      riskLevel: p.risk_level || 'low',
    })),
    recentComplaints,
    pendingApprovals,
    aiInsightsPreview: {
      isSampleData: false,
      predictiveAlerts: attentionAssets,
      repeatedComplaints: [],
    },
    recentActivity,
  };
}

export function isOpenComplaintStatus(status) {
  return OPEN_COMPLAINT_STATUSES.has(status);
}
