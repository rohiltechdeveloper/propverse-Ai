import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowRight,
  Bot,
  CalendarClock,
  Info,
  Loader2,
  Repeat,
  ShieldAlert,
  Sparkles,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ChartCard } from '../../components/common/ChartCard';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { StatusBadge } from '../../components/common/StatusBadge';
import { useAsyncData } from '../../hooks/useAsyncData';
import { insightService } from '../../services/insightService';
import { propertyService } from '../../services/propertyService';
import { formatDate } from '../../utils/formatters';

export function AiInsightsPage() {
  const { data: insights, loading, error, refetch } = useAsyncData(
    () => insightService.getInsights(),
    []
  );
  const { data: properties } = useAsyncData(
    () => propertyService.getProperties(),
    []
  );

  const [propertyFilter, setPropertyFilter] = useState('all');
  const [riskFilter, setRiskFilter] = useState('all');
  const [analyzingPropId, setAnalyzingPropId] = useState(null);

  const handleRunAnalysis = async (targetPropId) => {
    const pid = targetPropId && targetPropId !== 'all' ? targetPropId : properties?.[0]?.id;
    if (!pid) {
      toast.info('Register a property first before running AI analysis.');
      return;
    }
    setAnalyzingPropId(pid);
    try {
      const snap = await insightService.runPropertyAnalysis(pid);
      toast.success(
        `AI analysis complete for ${snap.property_name || `Property #${pid}`} (${snap.analyzed_record_count} records analyzed).`
      );
      await refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to run AI predictive maintenance analysis.');
    } finally {
      setAnalyzingPropId(null);
    }
  };

  const filteredPredictive = useMemo(() => {
    const items = insights?.predictiveMaintenance || [];
    return items.filter((item) => {
      const okProp = propertyFilter === 'all' || item.propertyId === propertyFilter;
      const okRisk = riskFilter === 'all' || item.riskLevel === riskFilter;
      return okProp && okRisk;
    });
  }, [insights, propertyFilter, riskFilter]);

  const filteredRepeated = useMemo(() => {
    const items = insights?.repeatedComplaints || [];
    return items.filter(
      (item) => propertyFilter === 'all' || item.propertyId === propertyFilter
    );
  }, [insights, propertyFilter]);

  const filteredRisks = useMemo(() => {
    const items = insights?.propertyRisks || [];
    return items.filter((item) => {
      const okProp = propertyFilter === 'all' || item.propertyId === propertyFilter;
      const okRisk = riskFilter === 'all' || item.riskLevel === riskFilter;
      return okProp && okRisk;
    });
  }, [insights, propertyFilter, riskFilter]);

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader
          title="AI Maintenance Insights"
          subtitle="Predictive diagnostics, repeated pattern detection, and portfolio risk highlights from PROPVERSE AI."
        />
        <LoadingSkeleton variant="cards" count={4} />
        <LoadingSkeleton variant="table" count={4} />
      </div>
    );
  }

  if (error) {
    return (
      <ErrorState
        title="Unable to load AI Insights"
        message={error}
        onRetry={refetch}
      />
    );
  }

  const hasAnyInsights =
    (insights?.predictiveMaintenance?.length || 0) > 0 ||
    (insights?.repeatedComplaints?.length || 0) > 0 ||
    (insights?.propertyRisks?.length || 0) > 0 ||
    (insights?.recommendations?.length || 0) > 0;

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Maintenance Insights"
        subtitle="Insights supplied by the PROPVERSE AI Predictive Maintenance Agent (advisory-only — never modifies emergencies or approvals)."
        badge={
          <span className="inline-flex items-center gap-1 rounded-md border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-xs font-medium text-[#2563EB]">
            <Bot className="h-3.5 w-3.5" />
            {insights?.aiEngineEnabled ? 'AI Engine Connected' : 'AI Engine Disabled'}
          </span>
        }
        actions={
          <button
            type="button"
            disabled={Boolean(analyzingPropId) || !(properties?.length > 0)}
            onClick={() => handleRunAnalysis(propertyFilter)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-[#1D4ED8] disabled:opacity-60"
          >
            {analyzingPropId ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Sparkles className="h-4 w-4" />
            )}
            {analyzingPropId
              ? 'Running AI Analysis…'
              : propertyFilter !== 'all'
                ? 'Analyze Selected Property'
                : 'Run AI Analysis'}
          </button>
        }
      />

      <div className="flex items-start gap-2.5 rounded-xl border border-blue-200 bg-blue-50/60 px-4 py-2.5 text-xs text-blue-900">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#2563EB]" />
        <span>
          AI recommendations are advisory only based on historical maintenance records. Active Tier 1 emergencies, repair jobs, and approvals are never altered automatically.
        </span>
      </div>

      {!hasAnyInsights ? (
        <EmptyState
          icon={Sparkles}
          title="No AI insights generated yet"
          description="Select a property and click Run AI Analysis to invoke the PROPVERSE AI Predictive Maintenance Agent against its complaint history."
        />
      ) : (
        <>
          {/* Filter Bar */}
          <div className="flex flex-wrap items-end gap-3 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs">
            <FilterDropdown
              label="Property"
              value={propertyFilter}
              onChange={setPropertyFilter}
              options={(properties || []).map((p) => ({ value: p.id, label: p.name }))}
              className="w-full sm:w-64"
            />
            <FilterDropdown
              label="Risk Level"
              value={riskFilter}
              onChange={setRiskFilter}
              options={[
                { value: 'high', label: 'High Risk' },
                { value: 'medium', label: 'Medium Risk' },
                { value: 'low', label: 'Low Risk' },
              ]}
              className="w-full sm:w-48"
            />
          </div>

          {/* 1. Predictive Maintenance */}
          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-semibold text-[#0F172A]">
                1. Predictive Maintenance Alerts
              </h2>
              <span className="text-xs text-[#64748B]">
                {filteredPredictive.length} items
              </span>
            </div>

            {filteredPredictive.length === 0 ? (
              <EmptyState title="No predictive alerts match your filter" />
            ) : (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {filteredPredictive.map((item) => (
                  <article
                    key={item.id}
                    className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="text-sm font-semibold text-[#0F172A]">{item.assetName}</p>
                        <p className="text-xs text-[#64748B]">{item.propertyName}</p>
                      </div>
                      <StatusBadge status={item.riskLevel} />
                    </div>

                    <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 text-xs space-y-1.5">
                      <p className="font-medium text-[#0F172A]">
                        Predicted Pattern: {item.predictedIssue}
                      </p>
                      <p className="text-[#64748B]">
                        Recommended Maintenance: {item.recommendedAction}
                      </p>
                      {item.supportingEvidence?.length > 0 && (
                        <ul className="list-disc pl-4 pt-1 text-[11px] text-[#64748B] space-y-0.5">
                          {item.supportingEvidence.slice(0, 3).map((ev, i) => (
                            <li key={i}>{ev}</li>
                          ))}
                        </ul>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#64748B]">
                      <div className="flex items-center gap-3">
                        {/* Confidence score ONLY rendered when supplied by backend */}
                        {item.confidenceScore !== null && item.confidenceScore !== undefined && (
                          <span>
                            Backend Confidence:{' '}
                            <strong className="text-[#0F172A]">
                              {Math.round(Number(item.confidenceScore) * 100)}%
                            </strong>
                          </span>
                        )}
                        {item.dueDate && (
                          <span className="inline-flex items-center gap-1">
                            <CalendarClock className="h-3.5 w-3.5" />
                            Due {formatDate(item.dueDate)}
                          </span>
                        )}
                      </div>
                      <Link
                        to={`/owner/property-passport?propertyId=${item.propertyId}`}
                        className="font-semibold text-[#2563EB] hover:text-[#1D4ED8]"
                      >
                        Inspect Asset History
                      </Link>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>

          {/* 2. Repeated Complaint Detection */}
          <section className="space-y-3">
            <div className="flex items-center gap-2">
              <Repeat className="h-4 w-4 text-[#F59E0B]" />
              <h2 className="text-base font-semibold text-[#0F172A]">
                2. Repeated Complaint Detection
              </h2>
            </div>

            {filteredRepeated.length === 0 ? (
              <EmptyState title="No repeated complaint patterns detected for selected property" />
            ) : (
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
                {filteredRepeated.map((rc) => (
                  <article
                    key={rc.id}
                    className="flex flex-col justify-between rounded-xl border border-amber-200 bg-white p-5 shadow-xs space-y-3"
                  >
                    <div className="space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="rounded bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                          {rc.frequency}
                        </span>
                        <span className="text-xs font-medium text-[#64748B]">
                          {rc.unitOrArea}
                        </span>
                      </div>
                      <h3 className="text-sm font-semibold text-[#0F172A]">{rc.issue}</h3>
                      <p className="text-xs font-medium text-[#2563EB]">{rc.propertyName}</p>
                      <p className="text-xs text-[#64748B]">
                        <strong className="text-[#0F172A]">Underlying Cause:</strong> {rc.possibleCause}
                      </p>
                      <p className="text-xs text-[#64748B]">
                        <strong className="text-[#0F172A]">Suggested Action:</strong> {rc.suggestedAction}
                      </p>
                    </div>

                    {rc.relatedComplaintIds?.length > 0 && (
                      <div className="border-t border-[#E2E8F0] pt-3">
                        <Link
                          to={`/owner/complaints/${rc.relatedComplaintIds[0]}`}
                          className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8]"
                        >
                          View Latest Ticket ({rc.relatedComplaintIds[0]})
                          <ArrowRight className="h-3.5 w-3.5" />
                        </Link>
                      </div>
                    )}
                  </article>
                ))}
              </div>
            )}
          </section>

          {/* 3. Property Risk Overview */}
          <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="lg:col-span-6">
              <ChartCard
                title="3. Property Risk Overview"
                subtitle="Critical complaint concentration and aging assets by property"
              >
                <div className="h-64 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={filteredRisks}
                      margin={{ top: 8, right: 8, left: -18, bottom: 0 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                      <XAxis
                        dataKey="propertyName"
                        tick={{ fontSize: 10, fill: '#64748B' }}
                        tickFormatter={(val) =>
                          val.length > 16 ? `${val.slice(0, 15)}…` : val
                        }
                      />
                      <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#64748B' }} />
                      <Tooltip
                        contentStyle={{
                          borderRadius: '8px',
                          border: '1px solid #E2E8F0',
                          fontSize: '12px',
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: '12px' }} />
                      <Bar
                        dataKey="criticalComplaints90d"
                        name="Critical Complaints (90d)"
                        fill="#DC2626"
                        radius={[4, 4, 0, 0]}
                        barSize={20}
                      />
                      <Bar
                        dataKey="agingAssetsCount"
                        name="Aging / Watched Assets"
                        fill="#F59E0B"
                        radius={[4, 4, 0, 0]}
                        barSize={20}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </ChartCard>
            </div>

            <div className="space-y-3 lg:col-span-6">
              <h2 className="flex items-center gap-2 text-base font-semibold text-[#0F172A]">
                <ShieldAlert className="h-4 w-4 text-[#DC2626]" />
                High-Attention Properties
              </h2>
              {filteredRisks.map((risk) => (
                <div
                  key={risk.propertyId}
                  className="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <Link
                      to={`/owner/properties/${risk.propertyId}`}
                      className="text-sm font-semibold text-[#0F172A] hover:text-[#2563EB]"
                    >
                      {risk.propertyName}
                    </Link>
                    <StatusBadge status={risk.riskLevel} />
                  </div>
                  <p className="mt-1 text-xs text-[#64748B]">{risk.summary}</p>
                  <div className="mt-2.5 flex items-center gap-4 text-xs text-[#64748B]">
                    <span>
                      90d Critical: <strong className="text-[#DC2626]">{risk.criticalComplaints90d}</strong>
                    </span>
                    <span>
                      Watched Assets: <strong className="text-[#0F172A]">{risk.agingAssetsCount}</strong>
                    </span>
                  </div>
                </div>
              ))}
            </div>
          </section>

          {/* 4. AI Recommendations */}
          <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-[#2563EB]" />
              <h2 className="text-base font-semibold text-[#0F172A]">
                4. AI Maintenance Priorities & Recommendations
              </h2>
            </div>

            <div className="divide-y divide-[#E2E8F0]">
              {(insights?.recommendations || []).map((rec) => (
                <div
                  key={rec.id}
                  className="flex flex-col gap-3 py-3.5 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded px-2 py-0.5 text-[11px] font-semibold ${
                          rec.priority === 'High'
                            ? 'bg-red-50 text-[#DC2626]'
                            : 'bg-amber-50 text-amber-800'
                        }`}
                      >
                        {rec.priority} Priority
                      </span>
                      <p className="text-sm font-semibold text-[#0F172A]">{rec.title}</p>
                    </div>
                    <p className="text-xs text-[#64748B]">
                      <strong className="text-[#0F172A]">{rec.propertyName}:</strong> {rec.description}
                    </p>
                  </div>
                  {rec.linkedRoute && (
                    <Link
                      to={rec.linkedRoute}
                      className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-semibold text-[#2563EB] hover:bg-blue-50"
                    >
                      Review Scope
                      <ArrowRight className="h-3.5 w-3.5" />
                    </Link>
                  )}
                </div>
              ))}
            </div>
          </section>
        </>
      )}
    </div>
  );
}
