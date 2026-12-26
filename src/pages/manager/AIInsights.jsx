import { useState } from 'react';
import { Bot, Info, Loader2, Repeat, ShieldAlert, Sparkles } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { toast } from 'sonner';
import { ChartCard } from '../../components/common/ChartCard';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { StatusBadge } from '../../components/common/StatusBadge';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerPropertyService } from '../../services/managerPropertyService';
import { managerService } from '../../services/managerService';
import { formatDate } from '../../utils/formatters';

export function AIInsights() {
  const { data, loading, error, refetch } = useAsyncData(() => managerService.getAiInsights(), []);
  const { data: properties } = useAsyncData(() => managerPropertyService.getAssignedProperties(), []);
  const [selectedPropertyId, setSelectedPropertyId] = useState('');
  const [running, setRunning] = useState(false);

  const handleRunAnalysis = async () => {
    const targetId = selectedPropertyId || properties?.[0]?.id;
    if (!targetId) {
      toast.info('No assigned properties available to analyze.');
      return;
    }
    setRunning(true);
    try {
      await managerService.runPropertyAiAnalysis(targetId);
      toast.success(`Live AI analysis completed for Property #${targetId}`);
      await refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to run AI analysis. Ensure FastAPI AI router is enabled.');
    } finally {
      setRunning(false);
    }
  };

  if (loading) return <LoadingSkeleton variant="cards" count={4} />;
  if (error || !data) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Insights"
        subtitle="Live predictive maintenance, repeated complaint detection, asset risk, and property health across assigned properties."
        badge={
          <span className="inline-flex items-center gap-1 rounded-md border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">
            <Bot className="h-3.5 w-3.5" /> Live AI Engine
          </span>
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {(properties || []).length > 0 && (
              <select
                value={selectedPropertyId || properties[0]?.id || ''}
                onChange={(e) => setSelectedPropertyId(e.target.value)}
                aria-label="Select property for AI analysis"
                className="h-9 rounded-lg border border-[#E2E8F0] bg-white px-2.5 text-xs"
              >
                {properties.map((p) => (
                  <option key={p.id} value={p.id}>
                    #{p.id} — {p.name}
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              disabled={running || !(properties || []).length}
              onClick={handleRunAnalysis}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60"
            >
              {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
              Run AI Analysis
            </button>
          </div>
        }
      />

      <div className="flex items-start gap-2 rounded-xl border border-blue-200 bg-blue-50/70 p-4 text-xs text-blue-900">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#2563EB]" />
        <p>{data.disclaimer}</p>
      </div>

      {/* 1. Predictive Maintenance */}
      <section className="space-y-3">
        <h2 className="text-base font-semibold text-[#0F172A] flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-[#2563EB]" /> 1. Predictive Maintenance (Predictions — Not Confirmed Defects)
        </h2>
        {data.predictiveMaintenance.length === 0 ? (
          <EmptyState
            title="No predictive maintenance snapshots yet"
            description='Select an assigned property above and click "Run AI Analysis" to generate live AI insights from the backend.'
          />
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            {data.predictiveMaintenance.map((p) => (
              <article key={p.id} className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-2.5 text-xs">
                <div className="flex justify-between gap-2">
                  <span className="font-semibold text-[#0F172A]">{p.assetName}</span>
                  <StatusBadge status={p.riskLevel} />
                </div>
                <p className="text-[#2563EB] font-medium">{p.propertyName}</p>
                <p className="text-[#0F172A]">{p.predictedIssue}</p>
                <p className="text-[#64748B]">{p.recommendation}</p>
                <div className="flex flex-wrap gap-3 pt-2 border-t border-[#E2E8F0] text-[#64748B]">
                  {p.confidenceScore !== null && p.confidenceScore !== undefined && (
                    <span>Backend Confidence: <strong className="text-[#0F172A]">{Math.round(p.confidenceScore * 100)}%</strong></span>
                  )}
                  {p.dueDate && <span>Due: <strong className="text-[#0F172A]">{formatDate(p.dueDate)}</strong></span>}
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {/* 2. Repeated Complaint Detection */}
      <section className="space-y-3">
        <h2 className="text-base font-semibold text-[#0F172A] flex items-center gap-2">
          <Repeat className="h-4 w-4 text-[#F59E0B]" /> 2. Repeated Complaint Detection
        </h2>
        {data.repeatedComplaints.length === 0 ? (
          <EmptyState title="No repeated complaints detected yet" />
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            {data.repeatedComplaints.map((rc) => (
              <div key={rc.id} className="rounded-xl border border-amber-200 bg-white p-5 shadow-xs text-xs space-y-1.5">
                <span className="inline-block rounded bg-amber-100 px-2 py-0.5 font-semibold text-amber-800">{rc.frequency}</span>
                <p className="text-sm font-semibold text-[#0F172A]">{rc.issue}</p>
                <p className="text-[#2563EB]">{rc.propertyName} — {rc.area}</p>
                <p className="text-[#64748B]"><strong>Possible Cause:</strong> {rc.possibleCause}</p>
                <p className="text-[#64748B]"><strong>Recommended Action:</strong> {rc.recommendation}</p>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* 3. Property Health & Risk Overview */}
      <ChartCard title="3. Property Health & Risk Overview" subtitle="Current maintenance condition score across assigned multi-owner properties">
        <div className="h-60 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data.propertyHealth} margin={{ top: 6, right: 10, left: -18, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
              <XAxis dataKey="name" tick={{ fontSize: 11, fill: '#64748B' }} />
              <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: '#64748B' }} />
              <Tooltip formatter={(v) => [`${v}%`, 'Health Score']} />
              <Bar dataKey="healthScore" radius={[4, 4, 0, 0]} barSize={36}>
                {(data.propertyHealth || []).map((p) => (
                  <Cell key={p.id} fill={p.healthScore >= 85 ? '#16A34A' : p.healthScore >= 75 ? '#F59E0B' : '#DC2626'} />
                ))}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        </div>
      </ChartCard>

      {/* 4. Maintenance Recommendations */}
      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3">
        <h2 className="text-base font-semibold text-[#0F172A] flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 text-[#2563EB]" /> 4. Maintenance Recommendations
        </h2>
        {data.recommendations.length === 0 ? (
          <p className="text-xs text-[#64748B]">No active AI maintenance recommendations yet.</p>
        ) : (
          <div className="divide-y divide-[#E2E8F0]">
            {data.recommendations.map((r) => (
              <div key={r.id} className="py-3 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`rounded px-2 py-0.5 font-semibold ${r.priority === 'High' ? 'bg-red-50 text-[#DC2626]' : 'bg-amber-50 text-amber-800'}`}>{r.priority}</span>
                  <p className="font-semibold text-[#0F172A]">{r.title}</p>
                </div>
                <p className="mt-1 text-[#64748B]">{r.propertyName} — {r.description}</p>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
