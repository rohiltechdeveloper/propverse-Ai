import { apiClient } from './apiClient.js';
import { unwrapItems } from './mappers.js';

export const insightService = {
  async getInsights(propertyId = 'all') {
    const { data } = await apiClient.get('/api/v1/ai-insights', {
      params: propertyId && propertyId !== 'all' ? { property_id: propertyId } : undefined,
    });

    const predictiveMaintenance = unwrapItems(data?.predictive_maintenance).map((item) => ({
      id: String(item.id),
      propertyId: String(item.property_id),
      propertyName: item.property_name || '',
      assetName: item.asset_name || 'Building System',
      predictedIssue: item.predicted_issue || '',
      recommendedAction: item.recommended_action || 'Schedule inspection',
      riskLevel: item.risk_level || 'medium',
      confidenceScore: null, // Predictive agent provides grounded evidence, never synthetic confidence %
      dueDate: null,
      causeStatus: item.cause_status || 'unconfirmed',
      supportingEvidence: Array.isArray(item.supporting_evidence) ? item.supporting_evidence : [],
      supportingComplaintIds: Array.isArray(item.supporting_complaint_ids)
        ? item.supporting_complaint_ids.map(String)
        : [],
      isCauseConfirmed: Boolean(item.is_cause_confirmed),
      generatedAt: item.generated_at || null,
    }));

    const repeatedComplaints = unwrapItems(data?.repeated_complaints).map((item, idx) => ({
      id: `rpt-${item.property_id}-${idx}`,
      propertyId: String(item.property_id),
      propertyName: item.property_name || '',
      unitOrArea: item.category || 'General',
      issue: `Repeated ${item.category || 'maintenance'} complaints`,
      frequency: `${item.count} complaints`,
      possibleCause: 'Click "Run AI Analysis" to analyze historical root-cause patterns with PropVerse AI.',
      suggestedAction: 'Schedule targeted inspection with assigned Property Manager',
      relatedComplaintIds: [],
    }));

    const propertyRisks = unwrapItems(data?.property_risks).map((p) => ({
      propertyId: String(p.property_id),
      propertyName: p.property_name || '',
      riskLevel: p.risk_level || 'low',
      healthScore: Number(p.health_score ?? 100),
      criticalComplaints90d: Number(p.critical_open ?? 0),
      agingAssetsCount: 0,
      summary: `Maintenance status: ${String(p.maintenance_status || 'healthy').replace(/_/g, ' ')} · Health score ${Number(p.health_score ?? 100)}%.`,
    }));

    const recommendations = unwrapItems(data?.recommendations).map((r) => ({
      id: String(r.id),
      propertyId: String(r.property_id),
      propertyName: r.property_name || '',
      title: r.title || 'Schedule preventive inspection',
      priority: r.priority === 'tier_1' ? 'High' : r.priority === 'tier_2' ? 'Medium' : 'Low',
      description: r.rationale || '',
      linkedRoute: `/owner/property-passport?propertyId=${r.property_id}`,
    }));

    const snapshots = unwrapItems(data?.snapshots).map((s) => ({
      id: String(s.id),
      propertyId: String(s.property_id),
      propertyName: s.property_name || '',
      historyStatus: s.history_status || 'analyzed',
      analyzedRecordCount: Number(s.analyzed_record_count ?? 0),
      createdAt: s.created_at || null,
    }));

    return {
      aiEngineEnabled: Boolean(data?.ai_engine_enabled),
      predictiveMaintenance,
      repeatedComplaints,
      propertyRisks,
      recommendations,
      snapshots,
    };
  },

  async runPropertyAnalysis(propertyId, maxRecords = 50) {
    const { data } = await apiClient.post(
      `/api/v1/properties/${propertyId}/ai-insights/run`,
      null,
      { params: { max_records: maxRecords }, timeout: 60000 }
    );
    return data;
  },
};
