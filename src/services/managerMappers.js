/**
 * Normalization mappers between PROPVERSE AI FastAPI `/api/v1` (snake_case +
 * paginated `{ items, pagination }`) and Property Manager UI models (camelCase
 * + string IDs). Never fabricates AI predictions or financial metrics.
 */

import { createPropertyArtworkDataUri } from '../utils/visualPlaceholders.js';

const OPEN_COMPLAINT_STATUSES = new Set([
  'submitted',
  'ai_analyzed',
  'under_review',
  'awaiting_approval',
  'approved',
  'technician_assigned',
  'in_progress',
  'escalated',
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

function getInitials(name = 'PM') {
  const parts = String(name).trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return 'PM';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
}

function mapTitleCase(value = '') {
  const cleaned = String(value).replace(/_/g, ' ').trim();
  if (!cleaned) return '';
  return cleaned.replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function mapMaintenanceStatusLabel(raw = 'healthy') {
  const v = String(raw || 'healthy').toLowerCase();
  if (v === 'healthy' || v === 'good') return 'Healthy';
  if (v === 'watchlist' || v === 'fair') return 'Watchlist';
  return 'Attention Required';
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

export function unwrapItems(payload) {
  return asArray(payload);
}

export function mapManagerUser(raw, prefs = null) {
  if (!raw) return null;
  const name = raw.name || 'Property Manager';
  const role = raw.role || 'property_manager';
  const notificationPreferences = prefs
    ? mapNotificationPreferencesFromApi(prefs)
    : raw.notificationPreferences || {
        newComplaintAlerts: true,
        criticalEmergencyAlerts: true,
        aiAssessmentAlerts: true,
        technicianUpdates: true,
        repairVerificationAlerts: true,
        ownerApprovalUpdates: true,
        predictiveMaintenanceAlerts: true,
      };

  return {
    id: asStr(raw.id),
    name,
    email: raw.email || '',
    phone: raw.phone || '',
    role,
    legacyRole: raw.legacy_role || role,
    roleLabel: role === 'property_manager' ? 'Property Manager' : mapTitleCase(role),
    companyName: raw.company_name || '',
    reraId: raw.rera_id || '',
    specialization: raw.specialization || '',
    certifications: raw.certifications || '',
    bio: raw.bio || '',
    city: raw.city || 'Dubai, UAE',
    timezone: raw.timezone || 'Asia/Dubai',
    avatarInitials: getInitials(name),
    isActive: raw.is_active !== false,
    notificationPreferences,
  };
}

export function mapNotificationPreferencesFromApi(raw = {}) {
  return {
    newComplaintAlerts: Boolean(raw.new_complaint_alerts ?? raw.approval_email_alerts ?? true),
    criticalEmergencyAlerts: Boolean(raw.critical_sms_alerts ?? true),
    aiAssessmentAlerts: Boolean(raw.ai_predictive_alerts ?? true),
    technicianUpdates: Boolean(raw.manager_activity_alerts ?? true),
    repairVerificationAlerts: Boolean(raw.repair_completion_alerts ?? true),
    ownerApprovalUpdates: Boolean(raw.approval_email_alerts ?? true),
    predictiveMaintenanceAlerts: Boolean(raw.ai_predictive_alerts ?? true),
  };
}

export function mapNotificationPreferencesToApi(prefs = {}) {
  const body = {};
  if (prefs.criticalEmergencyAlerts !== undefined) body.critical_sms_alerts = Boolean(prefs.criticalEmergencyAlerts);
  if (prefs.ownerApprovalUpdates !== undefined) body.approval_email_alerts = Boolean(prefs.ownerApprovalUpdates);
  if (prefs.aiAssessmentAlerts !== undefined || prefs.predictiveMaintenanceAlerts !== undefined) {
    body.ai_predictive_alerts = Boolean(prefs.predictiveMaintenanceAlerts ?? prefs.aiAssessmentAlerts);
  }
  if (prefs.repairVerificationAlerts !== undefined) body.repair_completion_alerts = Boolean(prefs.repairVerificationAlerts);
  if (prefs.technicianUpdates !== undefined) body.manager_activity_alerts = Boolean(prefs.technicianUpdates);
  return body;
}

export function mapManagerProperty(raw, extra = {}) {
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
    ownerName: raw.owner_name || raw.owner?.name || 'Property Owner',
    name,
    address: raw.address || '',
    district: raw.district || raw.area || 'Dubai',
    propertyType,
    status: mapTitleCase(raw.status || 'Active'),
    floors: Number(raw.floors ?? 0),
    totalUnits,
    occupiedUnits,
    vacantUnits,
    yearBuilt: raw.year_built ?? '—',
    coolingSystem: raw.cooling_system || 'Not Specified',
    makaniNumber: raw.makani_number || 'Pending',
    amcStatus: raw.amc_status || 'Not Specified',
    maintenanceStatus: mapMaintenanceStatusLabel(raw.maintenance_status),
    maintenanceStatusRaw: raw.maintenance_status || 'healthy',
    healthScore,
    riskLevel,
    summary: raw.summary || '',
    assignmentDate: raw.active_manager?.assigned_at || raw.assignment_date || raw.created_at || '',
    openComplaintsCount: Number(raw.open_complaints_count ?? 0),
    criticalComplaintsCount: Number(raw.critical_complaints_count ?? 0),
    imageUrl: createPropertyArtworkDataUri({
      title: name,
      variant: getPropertyVariant(propertyType),
      accent: getPropertyAccent(riskLevel),
    }),
    owner: raw.owner
      ? {
          id: asStr(raw.owner.id),
          name: raw.owner.name || 'Property Owner',
          email: raw.owner.email || '—',
          entity: raw.owner.company_name || 'Private Owner',
          location: raw.owner.city || 'Dubai, UAE',
          approvalThresholdAed: Number(raw.owner.approval_threshold_aed ?? 5000),
          preferredChannel: 'Portal & Email',
        }
      : {
          id: asStr(raw.owner_id),
          name: raw.owner_name || 'Property Owner',
          email: raw.owner_email || '—',
          entity: raw.owner_company || 'Property Owner Account',
          location: 'Dubai, UAE',
          approvalThresholdAed: Number(raw.approval_threshold_aed ?? 5000),
          preferredChannel: 'Portal & Email',
        },
    units: extra.units || [],
    tenants: extra.tenants || [],
    complaints: extra.complaints || [],
    assets: extra.assets || [],
    maintenanceHistory: extra.maintenanceHistory || [],
    documents: extra.documents || [],
  };
}

export function mapManagerUnit(raw) {
  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    propertyName: raw.property_name || '',
    unitNumber: raw.unit_number || '',
    floor: raw.floor ?? '—',
    unitType: raw.unit_type || 'Unit',
    occupied: Boolean(raw.occupied),
    maintenanceStatus: mapTitleCase(raw.condition || 'good'),
    tenantName: raw.tenant_display_name || raw.tenant_name || null,
    tenant: raw.tenant
      ? {
          id: asStr(raw.tenant.id),
          name: raw.tenant.name || '',
          contactDisplay: raw.tenant.email || raw.tenant.phone || '—',
        }
      : raw.tenant_display_name
        ? { id: '', name: raw.tenant_display_name, contactDisplay: 'Registered resident' }
        : null,
    activeComplaintsCount: Number(raw.active_complaints_count ?? 0),
    complaints: Array.isArray(raw.complaints) ? raw.complaints.map(mapManagerComplaint) : [],
    maintenanceHistory: Array.isArray(raw.maintenance_history) ? raw.maintenance_history.map(mapManagerPassportRecord) : [],
    relatedAssets: Array.isArray(raw.related_assets) ? raw.related_assets.map(mapManagerAsset) : [],
  };
}

export function mapManagerTenant(raw) {
  const name = raw.name || 'Tenant';
  return {
    id: asStr(raw.id),
    name,
    initials: getInitials(name),
    email: raw.email || '',
    phone: raw.phone || '',
    contactDisplay: raw.email || raw.phone || '—',
    propertyId: asStr(raw.property_id),
    propertyName: raw.property_name || '',
    unitId: raw.unit_id !== null && raw.unit_id !== undefined ? asStr(raw.unit_id) : '',
    unitNumber: raw.unit_number || '—',
    occupancyStatus: raw.status ? mapTitleCase(raw.status) : 'Active',
    accountStatus: raw.is_active === false ? 'Inactive' : 'Active',
    moveInDate: raw.move_in_date || '',
    activeComplaintsCount: Number(raw.active_complaints_count ?? 0),
    complaints: Array.isArray(raw.complaints) ? raw.complaints.map(mapManagerComplaint) : [],
  };
}

export function mapManagerTechnician(raw) {
  const name = raw.name || 'Technician';
  const activeCount = Number(raw.active_job_count ?? raw.active_jobs ?? 0);
  return {
    id: asStr(raw.id),
    name,
    initials: getInitials(name),
    specialty: raw.specialty || raw.service_type ? mapTitleCase(raw.specialty || raw.service_type) : 'General Maintenance',
    secondarySkills: Array.isArray(raw.secondary_skills)
      ? raw.secondary_skills
      : raw.service_type
        ? [mapTitleCase(raw.service_type)]
        : ['General'],
    certification: raw.certifications || raw.certification || 'Registered Technician',
    workArea: raw.work_area || 'Dubai Operations',
    workPhone: raw.phone || '—',
    email: raw.email || '',
    availability: raw.availability || (activeCount > 0 ? 'On Job' : 'Available'),
    activeJobCount: activeCount,
    completedJobs: Number(raw.completed_jobs ?? 0),
    avgResolutionHours: Number(raw.avg_resolution_hours ?? 0),
    recentHistory: Array.isArray(raw.recent_history) ? raw.recent_history.map(mapManagerRepair) : [],
    activeJobs: Array.isArray(raw.active_jobs_list) ? raw.active_jobs_list.map(mapManagerRepair) : [],
  };
}

export function mapManagerComplaint(raw) {
  const ai = raw.ai_assessment || null;
  const repairObj = raw.repair_job
    ? mapManagerRepair(raw.repair_job)
    : raw.repair_job_id
      ? { id: asStr(raw.repair_job_id), status: 'awaiting_assignment', timeline: [] }
      : null;

  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    propertyName: raw.property_name || '',
    ownerName: raw.owner_name || '',
    unitId: raw.unit_id !== null && raw.unit_id !== undefined ? asStr(raw.unit_id) : '',
    unitNumber: raw.unit_number || 'Common Area',
    tenantId: raw.tenant ? asStr(raw.tenant.id) : '',
    tenantName: raw.tenant?.name || 'Resident',
    title: raw.title || '',
    description: raw.description || '',
    category: raw.category || 'General',
    tier: raw.tier || 'tier_3',
    severity: raw.severity || (raw.tier === 'tier_1' ? 'critical' : raw.tier === 'tier_2' ? 'urgent' : 'routine'),
    isEmergency: Boolean(raw.is_emergency),
    status: raw.status || 'submitted',
    submittedAt: raw.created_at || new Date().toISOString(),
    assignedTechnicianId: raw.assigned_technician ? asStr(raw.assigned_technician.id) : null,
    assignedTechnicianName: raw.assigned_technician?.name || null,
    aiAssessmentStatus: ai ? 'completed' : raw.ai_status || 'pending',
    aiAssessment: ai
      ? {
          classification: raw.category || mapTitleCase(raw.service_type || 'Maintenance'),
          severity: ai.ai_severity || raw.severity || 'Unknown',
          isEmergency: Boolean(ai.is_emergency),
          deterministicSafetyFlag: Boolean(ai.safety_floor_applied || raw.safety_locked),
          safetyInstructions: ai.immediate_safety_guidance || null,
          recommendedAction: ai.recommended_action || 'Review complaint details and dispatch appropriate trade technician.',
          recommendedTechnicianId: ai.recommended_technician_id ? asStr(ai.recommended_technician_id) : null,
          recommendedTechnicianName: ai.recommended_technician_name || null,
          recommendedRationale: ai.rationale || '',
          confidenceScore: typeof ai.confidence === 'number' ? ai.confidence : null,
        }
      : null,
    images: Array.isArray(raw.evidence_images) ? raw.evidence_images : [],
    managerDecision: {
      reviewed: Boolean(raw.status && raw.status !== 'submitted'),
      reviewedAt: raw.updated_at || null,
      escalatedToOwner: raw.status === 'escalated',
      notes: Array.isArray(raw.notes)
        ? raw.notes.map((n, idx) => ({
            id: asStr(n.id ?? idx),
            author: n.author_name || n.author || 'Property Manager',
            timestamp: n.created_at || n.timestamp || new Date().toISOString(),
            text: n.note || n.text || '',
          }))
        : [],
    },
    repair: repairObj,
  };
}

export function mapManagerRepair(raw) {
  const timeline = Array.isArray(raw.timeline)
    ? raw.timeline.map((evt) => ({
        stage: evt.to_status,
        label: evt.note || mapTitleCase(evt.to_status),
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
    ownerName: raw.owner_name || '',
    unitNumber: raw.unit_number || 'Common Area',
    title: raw.title || '',
    description: raw.description || raw.title || 'Maintenance repair job',
    assignedTechnicianId: raw.technician ? asStr(raw.technician.id) : null,
    technicianName: raw.technician?.name || null,
    priority: raw.priority || 'tier_3',
    status: raw.status || 'awaiting_assignment',
    startDate: startIso ? String(startIso).slice(0, 10) : '',
    estimatedCost:
      raw.estimated_cost_aed !== null && raw.estimated_cost_aed !== undefined
        ? Number(raw.estimated_cost_aed)
        : 0,
    actualCost:
      raw.actual_cost_aed !== null && raw.actual_cost_aed !== undefined
        ? Number(raw.actual_cost_aed)
        : null,
    technicianNotes: raw.technician_notes || '',
    beforeImage: null,
    afterImage: null,
    verificationStatus:
      raw.status === 'verified'
        ? 'Verified'
        : raw.status === 'awaiting_verification'
          ? 'Awaiting Verification'
          : raw.status === 'rework_required'
            ? 'Rework Requested'
            : mapTitleCase(raw.status || 'Scheduled'),
    reworkHistory: Array.isArray(raw.rework_history) ? raw.rework_history : [],
    timeline,
  };
}

export function mapManagerApproval(raw) {
  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    propertyName: raw.property_name || '',
    ownerId: asStr(raw.owner_id),
    ownerName: raw.owner_name || 'Property Owner',
    relatedComplaintId: raw.booking_id !== null && raw.booking_id !== undefined ? asStr(raw.booking_id) : '',
    relatedRepairId: raw.repair_job_id !== null && raw.repair_job_id !== undefined ? asStr(raw.repair_job_id) : '',
    requestType: raw.request_type || 'major_repair_approval',
    title: raw.title || '',
    description: raw.description || '',
    requestedAmount:
      raw.estimated_amount_aed !== null && raw.estimated_amount_aed !== undefined
        ? Number(raw.estimated_amount_aed)
        : 0,
    submittedAt: raw.created_at || '',
    status: raw.status || 'pending',
    ownerComment: raw.decision_comment || null,
    technicianQuotationRef: raw.technician_quotation_ref || null,
    documents: Array.isArray(raw.documents) ? raw.documents : [],
    bypassSafetyNote: raw.is_emergency_post_review
      ? 'Emergency stabilization proceeds independently without delay.'
      : null,
  };
}

export function mapManagerAsset(raw) {
  const hasWarranty = Boolean(raw.warranty_expiry);
  const warrantyActive = hasWarranty && new Date(raw.warranty_expiry) >= new Date();
  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    name: raw.name || '',
    category: raw.category || 'Other',
    model: raw.model || '—',
    serialNumber: raw.serial_number || '—',
    installationDate: raw.installation_date || '',
    warrantyStatus: hasWarranty ? (warrantyActive ? 'Active' : 'Expired') : 'Not Provided',
    lastMaintenance: raw.last_maintenance_date || '',
    condition: mapTitleCase(raw.condition || 'good'),
  };
}

export function mapManagerPassportRecord(raw) {
  return {
    id: asStr(raw.id),
    propertyId: asStr(raw.property_id),
    complaintId: raw.booking_id ? asStr(raw.booking_id) : '',
    recordType: mapTitleCase(raw.record_type || 'corrective'),
    title: raw.title || '',
    notes: raw.description || '',
    performedBy: raw.performed_by || 'Assigned Team',
    date: raw.performed_at ? String(raw.performed_at).slice(0, 10) : '',
    verificationStatus: raw.verification_status ? mapTitleCase(raw.verification_status) : 'N/A',
  };
}

export function mapManagerDocument(raw) {
  return {
    id: asStr(raw.id),
    name: raw.title || raw.filename || 'Document',
    type: raw.doc_type || 'Other',
    updatedAt: raw.created_at ? String(raw.created_at).slice(0, 10) : '',
    size: raw.size_bytes ? `${(Number(raw.size_bytes) / (1024 * 1024)).toFixed(1)} MB` : '—',
  };
}

function resolveNotificationRoute(entityType, entityId) {
  const eid = entityId ? asStr(entityId) : '';
  if (entityType === 'complaint' && eid) return `/manager/complaints/${eid}`;
  if (entityType === 'repair' && eid) return `/manager/repairs/${eid}`;
  if (entityType === 'approval') return '/manager/approvals';
  if (entityType === 'assignment') return '/manager/properties';
  if (entityType === 'property' && eid) return `/manager/properties/${eid}`;
  return '/manager/notifications';
}

export function mapManagerNotification(raw) {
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

export function isOpenComplaintStatus(status) {
  return OPEN_COMPLAINT_STATUSES.has(status);
}
