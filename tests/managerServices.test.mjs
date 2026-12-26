import assert from 'node:assert/strict';
import test from 'node:test';
import { normalizeRole } from '../src/constants/domain.js';
import { apiClient, getAuthToken, setAuthToken } from '../src/services/apiClient.js';
import { managerApprovalService } from '../src/services/managerApprovalService.js';
import { managerComplaintService } from '../src/services/managerComplaintService.js';
import {
  mapManagerApproval,
  mapManagerComplaint,
  mapManagerProperty,
  mapManagerRepair,
} from '../src/services/managerMappers.js';
import { managerRepairService } from '../src/services/managerRepairService.js';
import { isManagerAuthorizedRole, managerService } from '../src/services/managerService.js';

test('RBAC allows only property_manager (and legacy alias manager) and blocks all other roles', () => {
  assert.equal(isManagerAuthorizedRole('property_manager'), true);
  assert.equal(isManagerAuthorizedRole('manager'), true);
  assert.equal(normalizeRole('service_provider'), 'technician');
  assert.equal(isManagerAuthorizedRole('property_owner'), false);
  assert.equal(isManagerAuthorizedRole('tenant'), false);
  assert.equal(isManagerAuthorizedRole('technician'), false);
  assert.equal(isManagerAuthorizedRole('super_admin'), false);
});

test('stale demo tokens are cleared automatically on getCurrentUser()', async () => {
  setAuthToken('demo-mgr-jwt-property_manager-12345');
  assert.equal(getAuthToken(), 'demo-mgr-jwt-property_manager-12345');
  const user = await managerService.getCurrentUser();
  assert.equal(user, null);
  assert.equal(getAuthToken(), null);
});

test('mappers normalize snake_case backend payloads into camelCase UI models with string IDs', () => {
  const prop = mapManagerProperty({
    id: 4,
    owner_id: 7,
    owner_name: 'Tariq',
    title: 'Marina Walk Residence',
    property_type: 'Residential Tower',
    district: 'Dubai Marina',
    total_units: 12,
    occupied_units: 10,
    maintenance_status: 'watchlist',
    health_score: 82,
    risk_level: 'medium',
  });
  assert.equal(prop.id, '4');
  assert.equal(prop.ownerId, '7');
  assert.equal(prop.name, 'Marina Walk Residence');
  assert.equal(prop.vacantUnits, 2);
  assert.equal(prop.maintenanceStatus, 'Watchlist');

  const cmp = mapManagerComplaint({
    id: 35,
    property_id: 4,
    property_name: 'Marina Walk Residence',
    title: 'AC cooling drop',
    tier: 'tier_2',
    status: 'submitted',
    ai_assessment: {
      ai_severity: 'urgent',
      is_emergency: false,
      recommended_action: 'Dispatch HVAC technician',
      confidence: 0.87,
    },
  });
  assert.equal(cmp.id, '35');
  assert.equal(cmp.propertyId, '4');
  assert.equal(cmp.aiAssessment.confidenceScore, 0.87);

  const rep = mapManagerRepair({
    id: 21,
    booking_id: 35,
    property_id: 4,
    status: 'awaiting_verification',
    estimated_cost_aed: 1250,
  });
  assert.equal(rep.id, '21');
  assert.equal(rep.complaintId, '35');
  assert.equal(rep.verificationStatus, 'Awaiting Verification');

  const apr = mapManagerApproval({
    id: 9,
    property_id: 4,
    booking_id: 35,
    repair_job_id: 21,
    estimated_amount_aed: 6200,
    is_emergency_post_review: true,
    status: 'pending',
  });
  assert.equal(apr.id, '9');
  assert.equal(apr.relatedComplaintId, '35');
  assert.equal(apr.relatedRepairId, '21');
  assert.ok(apr.bypassSafetyNote);
});

test('service validation guards enforce safety lock, self-approval block, and required inputs', async () => {
  await assert.rejects(
    () => managerComplaintService.addInternalNote('35', '   '),
    (err) => err.status === 422
  );
  await assert.rejects(
    () => managerComplaintService.attemptTierDowngrade('35'),
    (err) => err.status === 403 && err.code === 'DETERMINISTIC_SAFETY_LOCK'
  );
  await assert.rejects(
    () => managerRepairService.verifyRepair('21', { approved: false, notes: '  ' }),
    (err) => err.status === 422
  );
  await assert.rejects(
    () => managerApprovalService.approveRequestBlocked(),
    (err) => err.status === 403 && err.code === 'MANAGER_CANNOT_SELF_APPROVE'
  );
  await assert.rejects(
    () => managerApprovalService.createApprovalRequest({ propertyId: '', title: '', description: '' }),
    (err) => err.status === 422
  );
});

test('live login and approval creation send expected /api/v1 contracts', async () => {
  const originalAdapter = apiClient.defaults.adapter;
  const calls = [];
  apiClient.defaults.adapter = async (config) => {
    calls.push({ method: config.method, url: config.url, data: config.data });
    if (config.url === '/api/v1/auth/login') {
      return {
        status: 200,
        statusText: 'OK',
        headers: {},
        config,
        data: {
          access_token: 'live-jwt-mgr-123',
          user: { id: 8, name: 'Alex Morgan', email: 'manager@test.ae', role: 'property_manager' },
        },
      };
    }
    if (config.url === '/api/v1/notifications/preferences') {
      return { status: 200, statusText: 'OK', headers: {}, config, data: {} };
    }
    if (config.url === '/api/v1/approvals') {
      return {
        status: 201,
        statusText: 'Created',
        headers: {},
        config,
        data: {
          id: 55,
          property_id: 4,
          booking_id: 35,
          repair_job_id: 21,
          request_type: 'major_repair_approval',
          title: 'Compressor replacement',
          description: 'Exceeds owner threshold',
          estimated_amount_aed: 7400,
          status: 'pending',
        },
      };
    }
    throw new Error(`Unexpected URL: ${config.url}`);
  };

  try {
    const loginRes = await managerService.login({ email: 'manager@test.ae', password: 'Password!1' });
    assert.equal(loginRes.user.id, '8');
    assert.equal(loginRes.user.role, 'property_manager');
    assert.equal(getAuthToken(), 'live-jwt-mgr-123');

    const apr = await managerApprovalService.createApprovalRequest({
      propertyId: '4',
      relatedComplaintId: '35',
      relatedRepairId: '21',
      requestType: 'major_repair_approval',
      title: 'Compressor replacement',
      description: 'Exceeds owner threshold',
      requestedAmount: 7400,
    });
    assert.equal(apr.id, '55');
    const apprCall = calls.find((c) => c.url === '/api/v1/approvals');
    const parsedBody = JSON.parse(apprCall.data);
    assert.equal(parsedBody.property_id, 4);
    assert.equal(parsedBody.booking_id, 35);
    assert.equal(parsedBody.repair_job_id, 21);
  } finally {
    apiClient.defaults.adapter = originalAdapter;
    setAuthToken(null);
  }
});
