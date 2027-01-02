import { apiClient } from './apiClient.js';
import { unwrapItems } from './mappers.js';

export const marketplaceService = {
  // ---------------- Listings ----------------
  async listListings(params = {}) {
    const { data } = await apiClient.get('/api/v1/listings', {
      params: { page_size: 100, ...params },
    });
    return unwrapItems(data);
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
    const { data } = await apiClient.post(`/api/v1/owner/listings/${listingId}/ai-optimize`);
    return data;
  },

  // ---------------- Enquiries & Lead AI ----------------
  async listEnquiries(params = {}) {
    const { data } = await apiClient.get('/api/v1/enquiries', {
      params: { page_size: 100, ...params },
    });
    return unwrapItems(data);
  },

  async analyzeEnquiry(enquiryId) {
    const { data } = await apiClient.post(`/api/v1/owner/enquiries/${enquiryId}/analyze`);
    return data;
  },

  async updateEnquiry(enquiryId, payload) {
    const { data } = await apiClient.patch(`/api/v1/enquiries/${enquiryId}`, payload);
    return data;
  },

  // ---------------- Offers & Deal Intelligence AI ----------------
  async listOffers(params = {}) {
    const { data } = await apiClient.get('/api/v1/offers', {
      params: { page_size: 100, ...params },
    });
    return unwrapItems(data);
  },

  async analyzeOffer(offerId) {
    const { data } = await apiClient.post(`/api/v1/owner/offers/${offerId}/analyze`);
    return data;
  },

  async compareOffers(propertyId) {
    const { data } = await apiClient.post(`/api/v1/owner/properties/${propertyId}/offers/compare`);
    return data;
  },

  async getPropertyOfferIntelligence(propertyId) {
    const { data } = await apiClient.get(
      `/api/v1/owner/properties/${propertyId}/offers/intelligence`
    );
    return data;
  },

  async getNegotiationInsights(offerId) {
    const { data } = await apiClient.post(`/api/v1/owner/offers/${offerId}/negotiation-insights`);
    return data;
  },

  async acceptOffer(offerId, payload = {}) {
    const { data } = await apiClient.post(`/api/v1/owner/offers/${offerId}/accept`, payload);
    return data;
  },

  async rejectOffer(offerId, payload = {}) {
    const { data } = await apiClient.post(`/api/v1/owner/offers/${offerId}/reject`, payload);
    return data;
  },

  async counterOffer(offerId, payload) {
    const { data } = await apiClient.post(`/api/v1/offers/${offerId}/counter`, payload);
    return data;
  },

  // ---------------- Viewings ----------------
  async listViewings(params = {}) {
    const { data } = await apiClient.get('/api/v1/owner/viewings', { params });
    return unwrapItems(data);
  },

  async confirmViewing(viewingId, payload = {}) {
    const { data } = await apiClient.post(`/api/v1/owner/viewings/${viewingId}/confirm`, payload);
    return data;
  },

  async rejectViewing(viewingId, payload = {}) {
    const { data } = await apiClient.post(`/api/v1/owner/viewings/${viewingId}/reject`, payload);
    return data;
  },

  async cancelViewing(viewingId, payload = {}) {
    const { data } = await apiClient.post(`/api/v1/owner/viewings/${viewingId}/cancel`, payload);
    return data;
  },

  // ---------------- Follow-ups & Communication AI ----------------
  async listFollowups(params = {}) {
    const { data } = await apiClient.get('/api/v1/owner/followups', { params });
    return unwrapItems(data);
  },

  async getFollowupSummary() {
    const { data } = await apiClient.get('/api/v1/owner/followups/summary');
    return data;
  },

  async completeFollowup(taskId, payload = {}) {
    const { data } = await apiClient.post(`/api/v1/owner/followups/${taskId}/complete`, payload);
    return data;
  },

  async dismissFollowup(taskId, payload = {}) {
    const { data } = await apiClient.post(`/api/v1/owner/followups/${taskId}/dismiss`, payload);
    return data;
  },

  async suggestFollowupMessage(taskId) {
    const { data } = await apiClient.post(`/api/v1/owner/followups/${taskId}/suggest-message`);
    return data;
  },

  // ---------------- Property Trust AI (Read-only) ----------------
  async getPropertyTrustSummary(propertyId) {
    const { data } = await apiClient.get(`/api/v1/owner/properties/${propertyId}/trust-summary`);
    return data;
  },

  // ---------------- Brokers & Assignments ----------------
  async listBrokers() {
    const { data } = await apiClient.get('/api/v1/owner/brokers');
    return unwrapItems(data);
  },

  async inviteBroker(payload) {
    const { data } = await apiClient.post('/api/v1/owner/brokers/invite', payload);
    return data;
  },

  async listBrokerAssignments(params = {}) {
    const { data } = await apiClient.get('/api/v1/broker-assignments', { params });
    return unwrapItems(data);
  },

  async assignBrokerToProperty(propertyId, payload) {
    const { data } = await apiClient.post(
      `/api/v1/properties/${propertyId}/broker-assignments`,
      payload
    );
    return data;
  },

  async endBrokerAssignment(assignmentId) {
    const { data } = await apiClient.post(`/api/v1/broker-assignments/${assignmentId}/end`);
    return data;
  },

  // ---------------- Deals & Phase 8 Transactions ----------------
  async listDeals(params = {}) {
    const { data } = await apiClient.get('/api/v1/deals', { params });
    return unwrapItems(data);
  },

  async listTransactions(params = {}) {
    const { data } = await apiClient.get('/api/v1/owner/transactions', { params });
    return unwrapItems(data);
  },

  async getTransaction(txId) {
    const { data } = await apiClient.get(`/api/v1/owner/transactions/${txId}`);
    return data;
  },

  async confirmTransaction(txId, payload = {}) {
    const { data } = await apiClient.post(`/api/v1/owner/transactions/${txId}/confirm`, payload);
    return data;
  },

  async listTransactionPayments(txId) {
    const { data } = await apiClient.get(`/api/v1/owner/transactions/${txId}/payments`);
    return unwrapItems(data);
  },

  async listTransactionAgreements(txId) {
    const { data } = await apiClient.get(`/api/v1/owner/transactions/${txId}/agreements`);
    return unwrapItems(data);
  },

  async approveAgreement(agreementId, payload = {}) {
    const { data } = await apiClient.post(
      `/api/v1/owner/agreements/${agreementId}/approve`,
      payload
    );
    return data;
  },

  async getUpiConfig(propertyId) {
    const { data } = await apiClient.get('/api/v1/owner/upi-config', {
      params: propertyId ? { property_id: propertyId } : undefined,
    });
    return data;
  },

  async saveUpiConfig(payload) {
    const { data } = await apiClient.put('/api/v1/owner/upi-config', payload);
    return data;
  },

  async confirmPayment(paymentId, payload) {
    const { data } = await apiClient.post(`/api/v1/owner/payments/${paymentId}/confirm`, payload);
    return data;
  },

  async onboardRental(txId, payload = {}) {
    const { data } = await apiClient.post(
      `/api/v1/owner/transactions/${txId}/rental/onboard`,
      payload
    );
    return data;
  },

  async handoverRentalToManager(txId, payload) {
    const { data } = await apiClient.post(
      `/api/v1/owner/transactions/${txId}/rental/handover`,
      payload
    );
    return data;
  },

  async closeTransaction(txId, payload = {}) {
    const { data } = await apiClient.post(`/api/v1/owner/transactions/${txId}/close`, payload);
    return data;
  },
};
