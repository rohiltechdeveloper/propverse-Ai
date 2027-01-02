import { ApiServiceError, apiClient } from './apiClient.js';
import {
  mapAsset,
  mapComplaint,
  mapDocument,
  mapManagerAssignment,
  mapPassportRecord,
  mapProperty,
  mapUnit,
  unwrapItems,
} from './mappers.js';

export const propertyService = {
  async getProperties() {
    const { data } = await apiClient.get('/api/v1/properties', {
      params: { page_size: 100 },
    });
    return unwrapItems(data).map((raw) => mapProperty(raw));
  },

  async getPropertyById(propertyId) {
    const [propRes, unitsRes, complaintsRes, passportRes, historyRes] = await Promise.allSettled([
      apiClient.get(`/api/v1/properties/${propertyId}`),
      apiClient.get(`/api/v1/properties/${propertyId}/units`, { params: { page_size: 200 } }),
      apiClient.get('/api/v1/complaints', { params: { property_id: propertyId, page_size: 100 } }),
      apiClient.get(`/api/v1/properties/${propertyId}/passport`),
      apiClient.get(`/api/v1/properties/${propertyId}/manager-assignments/history`, {
        params: { page_size: 100 },
      }),
    ]);

    if (propRes.status === 'rejected') {
      throw propRes.reason;
    }

    const rawProp = propRes.value.data;
    const passportData = passportRes.status === 'fulfilled' ? passportRes.value.data : {};
    const assets = unwrapItems(passportData?.assets).map(mapAsset);
    const assetNameMap = Object.fromEntries(assets.map((a) => [a.id, a.name]));

    return mapProperty(rawProp, {
      units: unitsRes.status === 'fulfilled' ? unwrapItems(unitsRes.value.data).map(mapUnit) : [],
      complaints:
        complaintsRes.status === 'fulfilled'
          ? unwrapItems(complaintsRes.value.data).map(mapComplaint)
          : [],
      assets,
      maintenanceHistory: unwrapItems(passportData?.maintenance_records).map((r) =>
        mapPassportRecord(r, assetNameMap)
      ),
      documents: unwrapItems(passportData?.documents).map((d) =>
        mapDocument(d, rawProp.title || '')
      ),
      managerHistory:
        historyRes.status === 'fulfilled'
          ? unwrapItems(historyRes.value.data).map(mapManagerAssignment)
          : [],
    });
  },

  async createProperty(payload) {
    if (!payload?.name?.trim() || !payload?.address?.trim()) {
      throw new ApiServiceError('Property name and address are required.', { status: 422 });
    }

    const apiPayload = {
      title: payload.name.trim(),
      property_type: payload.propertyType || 'Residential Tower',
      district: payload.district?.trim() || 'Dubai',
      ownership_scope: payload.ownershipScope || 'full_building',
      address: payload.address.trim(),
      floors: payload.floors ? Number(payload.floors) : undefined,
      total_units_override: payload.totalUnits ? Number(payload.totalUnits) : undefined,
      year_built: payload.yearBuilt ? Number(payload.yearBuilt) : undefined,
      total_area_sqft: payload.totalAreaSqFt ? Number(payload.totalAreaSqFt) : undefined,
      makani_number: payload.makaniNumber?.trim() || undefined,
      title_deed_number: payload.titleDeedNumber?.trim() || undefined,
      master_community: payload.masterCommunity?.trim() || undefined,
      cooling_system: payload.chillerProvider?.trim() || undefined,
      bedrooms: payload.bedrooms !== undefined && payload.bedrooms !== '' ? Number(payload.bedrooms) : undefined,
      bathrooms: payload.bathrooms !== undefined && payload.bathrooms !== '' ? Number(payload.bathrooms) : undefined,
      kitchens: payload.kitchens !== undefined && payload.kitchens !== '' ? Number(payload.kitchens) : undefined,
      living_rooms: payload.livingRooms !== undefined && payload.livingRooms !== '' ? Number(payload.livingRooms) : undefined,
      dewa_premise_number: payload.dewaPremiseNumber?.trim() || undefined,
      amc_status: payload.amcStatus?.trim() || undefined,
      amc_expiry_date: payload.amcExpiryDate || undefined,
      security_desk_phone: payload.securityDeskPhone?.trim() || undefined,
      emergency_access_notes: payload.emergencyAccessNotes?.trim() || undefined,
      summary: payload.summary?.trim() || undefined,
    };
    const { data } = await apiClient.post('/api/v1/properties', apiPayload);
    return mapProperty(data);
  },

  async updateProperty(propertyId, payload) {
    const apiPayload = {};
    if (payload.name !== undefined) apiPayload.title = payload.name.trim();
    if (payload.propertyType !== undefined) apiPayload.property_type = payload.propertyType;
    if (payload.district !== undefined) apiPayload.district = payload.district.trim();
    if (payload.ownershipScope !== undefined) apiPayload.ownership_scope = payload.ownershipScope;
    if (payload.address !== undefined) apiPayload.address = payload.address.trim();
    if (payload.floors !== undefined && payload.floors !== '') apiPayload.floors = Number(payload.floors);
    if (payload.totalUnits !== undefined) apiPayload.total_units_override = Number(payload.totalUnits);
    if (payload.yearBuilt !== undefined && payload.yearBuilt !== '') apiPayload.year_built = Number(payload.yearBuilt);
    if (payload.totalAreaSqFt !== undefined && payload.totalAreaSqFt !== '') apiPayload.total_area_sqft = Number(payload.totalAreaSqFt);
    if (payload.makaniNumber !== undefined) apiPayload.makani_number = payload.makaniNumber.trim();
    if (payload.titleDeedNumber !== undefined) apiPayload.title_deed_number = payload.titleDeedNumber.trim();
    if (payload.masterCommunity !== undefined) apiPayload.master_community = payload.masterCommunity.trim();
    if (payload.chillerProvider !== undefined) apiPayload.cooling_system = payload.chillerProvider.trim();
    if (payload.dewaPremiseNumber !== undefined) apiPayload.dewa_premise_number = payload.dewaPremiseNumber.trim();
    if (payload.amcStatus !== undefined) apiPayload.amc_status = payload.amcStatus.trim();
    if (payload.amcExpiryDate !== undefined) apiPayload.amc_expiry_date = payload.amcExpiryDate || undefined;
    if (payload.securityDeskPhone !== undefined) apiPayload.security_desk_phone = payload.securityDeskPhone.trim();
    if (payload.emergencyAccessNotes !== undefined) apiPayload.emergency_access_notes = payload.emergencyAccessNotes.trim();
    if (payload.summary !== undefined) apiPayload.summary = payload.summary;

    const { data } = await apiClient.patch(`/api/v1/properties/${propertyId}`, apiPayload);
    return mapProperty(data);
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

  async uploadPropertyImages(propertyId, files = []) {
    if (!files.length) return { uploaded: 0, items: [] };
    const formData = new FormData();
    files.forEach((f) => formData.append('files', f));
    const { data } = await apiClient.post(
      `/api/v1/properties/${propertyId}/images`,
      formData,
      { headers: { 'Content-Type': 'multipart/form-data' } }
    );
    return data;
  },

  async uploadPropertyDocument(
    propertyId,
    file,
    {
      title,
      docType = 'Title Deed',
      documentTypeHint,
      expiresAt,
      runVerification = false,
      verificationScenario = 'property_ownership_verification',
    } = {}
  ) {
    if (!file) {
      throw new ApiServiceError('Please select a document file to upload.', { status: 422 });
    }
    const contentType = file.type || 'application/pdf';
    const { data } = await apiClient.post(
      `/api/v1/properties/${propertyId}/documents/upload`,
      file,
      {
        params: {
          filename: file.name,
          title: (title || file.name).slice(0, 200),
          doc_type: String(docType || 'Title Deed').slice(0, 60),
          document_type_hint: documentTypeHint || undefined,
          expires_at: expiresAt || undefined,
          run_verification: Boolean(runVerification),
          verification_scenario: verificationScenario,
        },
        headers: { 'Content-Type': contentType },
        timeout: 60000,
      }
    );
    return data;
  },

  async downloadPropertyDocument(propertyId, documentId) {
    const response = await apiClient.get(
      `/api/v1/properties/${propertyId}/documents/${documentId}/download`,
      { responseType: 'blob' }
    );
    return response.data;
  },

  async evaluatePropertyVerification(
    propertyId,
    {
      documentIds = [],
      verificationScenario = 'property_ownership_verification',
      threadId,
      jobId,
    } = {}
  ) {
    const { data } = await apiClient.post(
      `/api/v1/properties/${propertyId}/verification/evaluate`,
      {
        verification_scenario: verificationScenario,
        document_ids: documentIds.map((id) => Number(id)).filter((n) => Number.isFinite(n) && n > 0),
        thread_id: threadId || undefined,
        job_id: jobId || undefined,
      },
      { timeout: 240000 }
    );
    return data;
  },

  async getPropertyVerificationRun(propertyId, threadId) {
    const { data } = await apiClient.get(
      `/api/v1/properties/${propertyId}/verification/runs/${encodeURIComponent(threadId)}`
    );
    return data;
  },

  async resumePropertyVerification(
    propertyId,
    {
      threadId,
      jobId,
      action,
      decisionNotes = '',
      findingIds = [],
      updatedDocumentIds = [],
    }
  ) {
    const { data } = await apiClient.post(
      `/api/v1/properties/${propertyId}/verification/resume`,
      {
        thread_id: threadId,
        job_id: jobId,
        action,
        decision_notes: decisionNotes,
        finding_ids: findingIds,
        updated_document_ids: updatedDocumentIds.map((id) => Number(id)).filter((n) => Number.isFinite(n) && n > 0),
      },
      { timeout: 240000 }
    );
    return data;
  },
};
