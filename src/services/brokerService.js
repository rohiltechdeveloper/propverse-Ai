import { apiClient, setAuthToken } from './apiClient.js';

function unwrap(data) {
  if (Array.isArray(data)) return data;
  if (Array.isArray(data?.items)) return data.items;
  return [];
}

export const brokerService = {
  // ---------------- Auth ----------------
  async login({ email, password }) {
    const { data } = await apiClient.post('/api/v1/auth/login', { email, password });
    if (data?.access_token) setAuthToken(data.access_token);
    return data;
  },

  async registerBroker(payload) {
    const { data } = await apiClient.post('/api/v1/auth/register-broker', payload);
    if (data?.access_token) setAuthToken(data.access_token);
    return data;
  },

  async getMe() {
    const { data } = await apiClient.get('/api/v1/auth/me');
    return data;
  },

  logout() {
    setAuthToken(null);
  },

  // ---------------- Dashboard & Assignments ----------------
  async getDashboard() {
    const { data } = await apiClient.get('/api/v1/broker/dashboard');
    return data;
  },

  async listAssignments(params = {}) {
    const { data } = await apiClient.get('/api/v1/broker-assignments', { params });
    return unwrap(data);
  },

  async updateAssignmentStatus(assignmentId, status) {
    const { data } = await apiClient.patch(`/api/v1/broker-assignments/${assignmentId}`, { status });
    return data;
  },

  // ---------------- AI Property Discovery ----------------
  async searchPropertiesAI(query) {
    const { data } = await apiClient.post('/api/v1/ai/search', { query }, { timeout: 90000 });
    return data;
  },

  // ---------------- Listings, Photos & Listing Intelligence AI ----------------
  async listListings(params = {}) {
    const { data } = await apiClient.get('/api/v1/listings', {
      params: { page_size: 100, ...params },
    });
    return unwrap(data);
  },

  async createListing(payload) {
    const { data } = await apiClient.post('/api/v1/listings', payload);
    return data;
  },

  async publishListing(listingId) {
    const { data } = await apiClient.post(`/api/v1/listings/${listingId}/publish`);
    return data;
  },

  async pauseListing(listingId) {
    const { data } = await apiClient.post(`/api/v1/listings/${listingId}/pause`);
    return data;
  },

  async aiOptimizeListing(listingId) {
    const { data } = await apiClient.post(
      `/api/v1/broker/automation/listings/${listingId}/ai-optimize`,
      {},
      { timeout: 90000 }
    );
    return data;
  },

  async getPropertyTrustSummary(propertyId) {
    const { data } = await apiClient.get(
      `/api/v1/broker/automation/properties/${propertyId}/trust-summary`,
      { timeout: 90000 }
    );
    return data;
  },

  async getPropertyImages(propertyId) {
    const { data } = await apiClient.get(`/api/v1/properties/${propertyId}/images`);
    return unwrap(data);
  },

  async uploadPropertyImages(propertyId, files = []) {
    const formData = new FormData();
    files.forEach((f) => formData.append('files', f));
    const { data } = await apiClient.post(`/api/v1/properties/${propertyId}/images`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    });
    return data;
  },

  async deletePropertyImage(propertyId, imageId) {
    const { data } = await apiClient.delete(`/api/v1/properties/${propertyId}/images/${imageId}`);
    return data;
  },

  // ---------------- Enquiries & Lead Intelligence AI ----------------
  async listEnquiries(params = {}) {
    const { data } = await apiClient.get('/api/v1/enquiries', {
      params: { page_size: 100, ...params },
    });
    return unwrap(data);
  },

  async updateEnquiry(enquiryId, payload) {
    const { data } = await apiClient.patch(`/api/v1/enquiries/${enquiryId}`, payload);
    return data;
  },

  async analyzeEnquiry(enquiryId) {
    const { data } = await apiClient.post(
      `/api/v1/broker/automation/enquiries/${enquiryId}/analyze`,
      {},
      { timeout: 90000 }
    );
    return data;
  },

  // ---------------- Viewings ----------------
  async listViewings(params = {}) {
    const { data } = await apiClient.get('/api/v1/broker/viewings', { params });
    return unwrap(data);
  },

  async createViewing(payload) {
    const { data } = await apiClient.post('/api/v1/broker/viewings', payload);
    return data;
  },

  async confirmViewing(viewingId) {
    const { data } = await apiClient.post(`/api/v1/broker/viewings/${viewingId}/confirm`, {});
    return data;
  },

  async rejectViewing(viewingId, reason = '') {
    const { data } = await apiClient.post(
      `/api/v1/broker/viewings/${viewingId}/reject`,
      reason ? { reason } : {}
    );
    return data;
  },

  async cancelViewing(viewingId) {
    const { data } = await apiClient.post(`/api/v1/broker/viewings/${viewingId}/cancel`, {});
    return data;
  },

  async downloadViewingIcs(viewingId) {
    const res = await apiClient.get(`/api/v1/broker/viewings/${viewingId}/calendar.ics`, {
      responseType: 'blob',
    });
    return res.data;
  },

  // ---------------- Follow-ups & Communication AI ----------------
  async getFollowupSummary() {
    const { data } = await apiClient.get('/api/v1/broker/followups/summary');
    return data;
  },

  async listFollowups(params = {}) {
    const { data } = await apiClient.get('/api/v1/broker/followups', { params });
    return unwrap(data);
  },

  async createFollowup(payload) {
    const { data } = await apiClient.post('/api/v1/broker/followups', payload);
    return data;
  },

  async completeFollowup(taskId, notes = '') {
    const { data } = await apiClient.post(`/api/v1/broker/followups/${taskId}/complete`, {
      completion_notes: notes || null,
      contact_recorded: true,
    });
    return data;
  },

  async dismissFollowup(taskId) {
    const { data } = await apiClient.post(`/api/v1/broker/followups/${taskId}/dismiss`, {});
    return data;
  },

  async suggestFollowupMessage(taskId) {
    const { data } = await apiClient.post(
      `/api/v1/broker/followups/${taskId}/suggest-message`,
      {},
      { timeout: 90000 }
    );
    return data;
  },

  async sendFollowupMessage(taskId, payload) {
    const { data } = await apiClient.post(`/api/v1/broker/followups/${taskId}/send-message`, payload);
    return data;
  },

  // ---------------- Deals, Deal Intelligence AI & Transactions ----------------
  async listDeals() {
    const { data } = await apiClient.get('/api/v1/deals');
    return unwrap(data);
  },

  async listTransactions() {
    const { data } = await apiClient.get('/api/v1/broker/transactions');
    return unwrap(data);
  },

  async getTransaction(txId) {
    const { data } = await apiClient.get(`/api/v1/broker/transactions/${txId}`);
    return data;
  },

  async listTxDocuments(txId) {
    const { data } = await apiClient.get(`/api/v1/broker/transactions/${txId}/documents`);
    return unwrap(data);
  },

  async downloadTxDocument(docId) {
    const res = await apiClient.get(`/api/v1/broker/documents/${docId}/download`, {
      responseType: 'blob',
    });
    return res.data;
  },

  async listTxAgreements(txId) {
    const { data } = await apiClient.get(`/api/v1/broker/transactions/${txId}/agreements`);
    return unwrap(data);
  },

  async createAgreement(txId, payload) {
    const { data } = await apiClient.post(`/api/v1/broker/transactions/${txId}/agreements`, payload);
    return data;
  },

  async listTxPayments(txId) {
    const { data } = await apiClient.get(`/api/v1/broker/transactions/${txId}/payments`);
    return unwrap(data);
  },

  async listPaymentReminders(txId) {
    const { data } = await apiClient.get(`/api/v1/broker/transactions/${txId}/payment-reminders`);
    return unwrap(data);
  },

  async getPaymentUpiInstructions(paymentId) {
    const { data } = await apiClient.get(`/api/v1/broker/payments/${paymentId}/upi-instructions`);
    return data;
  },

  async updateRegistration(txId, payload) {
    const { data } = await apiClient.patch(`/api/v1/broker/transactions/${txId}/registration`, payload);
    return data;
  },

  async listOffers() {
    const { data } = await apiClient.get('/api/v1/offers');
    return unwrap(data);
  },

  async analyzeOffer(offerId) {
    const { data } = await apiClient.post(
      `/api/v1/broker/offers/${offerId}/analyze`,
      {},
      { timeout: 90000 }
    );
    return data;
  },

  async getNegotiationInsights(offerId) {
    const { data } = await apiClient.post(
      `/api/v1/broker/offers/${offerId}/negotiation-insights`,
      {},
      { timeout: 90000 }
    );
    return data;
  },

  async getPropertyOfferIntelligence(propertyId) {
    const { data } = await apiClient.get(
      `/api/v1/broker/properties/${propertyId}/offers/intelligence`,
      { timeout: 90000 }
    );
    return data;
  },

  // ---------------- Automation Events & Runs ----------------
  async listAutomationEvents() {
    const { data } = await apiClient.get('/api/v1/broker/automation/events');
    return unwrap(data);
  },

  async listAutomationRuns() {
    const { data } = await apiClient.get('/api/v1/broker/automation/runs');
    return unwrap(data);
  },

  async retryAutomationRun(runId) {
    const { data } = await apiClient.post(`/api/v1/broker/automation/runs/${runId}/retry`);
    return data;
  },
};
