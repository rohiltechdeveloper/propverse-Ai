import assert from 'node:assert/strict';
import test from 'node:test';
import { apiClient, getAuthToken, setAuthToken } from '../src/services/apiClient.js';
import { approvalService } from '../src/services/approvalService.js';
import { authService, isOwnerAuthorizedRole } from '../src/services/authService.js';
import { complaintService } from '../src/services/complaintService.js';
import { managerService } from '../src/services/managerService.js';
import {
  mapApproval,
  mapComplaint,
  mapManager,
  mapManagerAssignment,
  mapNotification,
  mapOwnerDashboard,
  mapProperty,
  mapRepair,
  mapUser,
  unwrapItems,
} from '../src/services/mappers.js';
import { propertyService } from '../src/services/propertyService.js';
import { formatCurrency } from '../src/utils/formatters.js';

test('RBAC permits ONLY property_owner and blocks all other roles', () => {
  assert.equal(isOwnerAuthorizedRole('property_owner'), true);
  assert.equal(isOwnerAuthorizedRole('property_manager'), false);
  assert.equal(isOwnerAuthorizedRole('tenant'), false);
  assert.equal(isOwnerAuthorizedRole('technician'), false);
  assert.equal(isOwnerAuthorizedRole('super_admin'), false);
});

test('stale demo tokens are rejected and cleared on getCurrentUser', async () => {
  setAuthToken('demo-jwt-token-property_owner-123');
  const current = await authService.getCurrentUser();
  assert.equal(current, null);
  assert.equal(getAuthToken(), null);
});

test('service validation guards work before network calls', async () => {
  await assert.rejects(() => authService.login({ email: '', password: '' }), /required/i);
  await assert.rejects(() => authService.updateApprovalThreshold(-10), /non-negative/i);
  await assert.rejects(() => propertyService.createProperty({ name: '', address: '' }), /required/i);
  await assert.rejects(() => managerService.removeAssignment('1', '  '), /reason/i);
  await assert.rejects(
    () => approvalService.submitApprovalDecision('1', { decision: 'rejected', comment: '  ' }),
    /required/i
  );
  await assert.rejects(
    () => complaintService.requestTierAdjustment('1', { requestedTier: 'tier_2' }),
    (err) => err.status === 403 && err.code === 'OWNER_READ_ONLY_COMPLAINT_TRIAGE'
  );
});

test('authService.login posts to /api/v1/auth/login and stores bearer token', async () => {
  const prevAdapter = apiClient.defaults.adapter;
  apiClient.defaults.adapter = async (config) => {
    assert.equal(config.method, 'post');
    assert.equal(config.url, '/api/v1/auth/login');
    return {
      data: {
        access_token: 'live-jwt-abc',
        user: {
          id: 7,
          name: 'Tariq Owner',
          email: 'owner@propverse-ai.local',
          role: 'property_owner',
          legacy_role: 'owner',
          approval_threshold_aed: 5000,
        },
      },
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    };
  };
  try {
    const res = await authService.login({ email: 'owner@propverse-ai.local', password: 'secret' });
    assert.equal(res.user.id, '7');
    assert.equal(res.user.role, 'property_owner');
    assert.equal(getAuthToken(), 'live-jwt-abc');
    setAuthToken(null);
  } finally {
    apiClient.defaults.adapter = prevAdapter;
  }
});

test('mappers convert /api/v1 snake_case paginated payloads into Owner UI models with string IDs', () => {
  const user = mapUser({
    id: 12,
    name: 'Tariq Al Mansoori',
    email: 'tariq@test.ae',
    role: 'property_owner',
    legacy_role: 'owner',
    approval_threshold_aed: 7500,
    company_name: 'Al Mansoori Holdings',
  });
  assert.equal(user.id, '12');
  assert.equal(user.approvalThresholdAed, 7500);
  assert.equal(user.avatarInitials, 'TM');

  const props = unwrapItems({
    items: [
      {
        id: 101,
        owner_id: 12,
        title: 'Marina Heights',
        property_type: 'Residential Tower',
        district: 'Dubai Marina',
        ownership_scope: 'full_building',
        title_deed_number: 'DLD-12345',
        dewa_premise_number: '998877665',
        security_desk_phone: '+971 4 550 0000',
        total_units: 20,
        occupied_units: 18,
        health_score: 74,
        risk_level: 'high',
        active_manager: { id: 7, name: 'Alex Morgan', email: 'alex@test.ae' },
        open_complaints_count: 2,
      },
    ],
    pagination: { page: 1, page_size: 20, total_items: 1, total_pages: 1 },
  }).map((p) => mapProperty(p));
  assert.equal(props[0].id, '101');
  assert.equal(props[0].vacantUnits, 2);
  assert.equal(props[0].titleDeedNumber, 'DLD-12345');
  assert.equal(props[0].dewaPremiseNumber, '998877665');
  assert.equal(props[0].assignedManager.id, '7');
  assert.equal(props[0].healthStatus, 'Attention Required');

  const cmp = mapComplaint({
    id: 55,
    property_id: 101,
    property_name: 'Marina Heights',
    title: 'Leak near panel',
    tier: 'tier_1',
    is_emergency: true,
    safety_locked: true,
    status: 'in_progress',
    repair_job_id: 99,
    created_at: '2026-12-20T10:00:00',
  });
  assert.equal(cmp.id, '55');
  assert.equal(cmp.repairId, '99');

  const rep = mapRepair({
    id: 99,
    booking_id: 55,
    property_id: 101,
    title: 'Seal leak',
    status: 'awaiting_verification',
    estimated_cost_aed: 4500,
    started_at: '2026-12-20T12:00:00',
  });
  assert.equal(rep.id, '99');
  assert.equal(rep.complaintId, '55');

  const apr = mapApproval({
    id: 8,
    owner_id: 12,
    property_id: 101,
    booking_id: 55,
    repair_job_id: 99,
    title: 'Panel drying',
    estimated_amount_aed: 9200,
    is_emergency_post_review: true,
    events: [{ event_type: 'created', actor_role: 'property_manager', comment: 'Submitted', created_at: '2026-12-20T13:00:00' }],
  });
  assert.equal(apr.id, '8');
  assert.equal(apr.history[0].action, 'Created');

  const asg = mapManagerAssignment({ id: 3, owner_id: 12, property_id: 101, property_name: 'Marina Heights', manager_id: 7, manager_name: 'Alex Morgan', status: 'active' });
  const mgr = mapManager({ id: 7, name: 'Alex Morgan', other_owners_count: 2 }, [asg]);
  assert.equal(mgr.activePropertyNames[0], 'Marina Heights');

  const notif = mapNotification({ id: 4, title: 'Alert', entity_type: 'approval', entity_id: '8', is_read: false });
  assert.equal(notif.route, '/owner/approvals?selected=8');

  const dash = mapOwnerDashboard({ kpis: { total_properties: 1, total_units: 20, occupied_units: 18, average_health_score: 74 }, complaints_by_tier: { tier_1: 1 } });
  assert.equal(dash.tierDistribution[0].count, 1);
  assert.equal(dash.kpis.occupancyRate, 90);
  assert.equal(formatCurrency(14800), 'AED 14,800');
});
