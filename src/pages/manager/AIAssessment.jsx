import { useMemo, useState } from 'react';
import { Bot, Clock, Info, ShieldAlert } from 'lucide-react';
import { Link } from 'react-router-dom';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerComplaintService } from '../../services/managerComplaintService';
import { formatDateTime } from '../../utils/formatters';

export function AIAssessment() {
  const { data: complaints, loading, error, refetch } = useAsyncData(() => managerComplaintService.getComplaints(), []);
  const [statusFilter, setStatusFilter] = useState('all');

  const items = useMemo(
    () => (complaints || []).filter((c) => statusFilter === 'all' || c.aiAssessmentStatus === statusFilter),
    [complaints, statusFilter]
  );

  if (loading) return <LoadingSkeleton variant="cards" count={4} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Assessment Review Workspace"
        subtitle="Inspect AI-generated triage classifications separately from human operational decisions. No frontend AI inference runs here."
        badge={<span className="rounded-md border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-xs font-semibold text-[#2563EB]">Sample Backend Data</span>}
      />

      <div className="flex items-start gap-2.5 rounded-xl border border-blue-200 bg-blue-50/70 p-4 text-xs text-blue-900">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#2563EB]" />
        <p>AI assessments belong strictly to the shared LangGraph backend. Missing or pending assessments display honest waiting/unavailable states without fabricating predictions.</p>
      </div>

      <FilterDropdown
        label="Assessment Status"
        value={statusFilter}
        onChange={setStatusFilter}
        options={[
          { value: 'completed', label: 'Analyzed' },
          { value: 'pending', label: 'Pending AI' },
          { value: 'unavailable', label: 'Unavailable' },
        ]}
        className="w-56"
      />

      {items.length === 0 ? (
        <EmptyState icon={Bot} title="No complaints match the selected AI assessment status" />
      ) : (
        <div className="space-y-4">
          {items.map((c) => (
            <article key={c.id} className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Link to={`/manager/complaints/${c.id}`} className="text-xs font-bold text-[#2563EB] hover:underline">{c.id}</Link>
                    <TierBadge tier={c.tier} compact />
                    <StatusBadge status={c.aiAssessmentStatus === 'completed' ? 'Active' : c.aiAssessmentStatus === 'pending' ? 'pending' : 'submitted'} labelOverride={`AI: ${c.aiAssessmentStatus}`} />
                  </div>
                  <h2 className="mt-1 text-base font-semibold text-[#0F172A]">{c.title}</h2>
                  <p className="text-xs text-[#64748B]">{c.propertyName} · Unit {c.unitNumber}</p>
                </div>
                <Link to={`/manager/complaints/${c.id}`} className="rounded-lg border border-[#E2E8F0] px-3 py-1.5 text-xs font-semibold text-[#2563EB] hover:bg-blue-50">
                  Open Operational Workflow
                </Link>
              </div>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <div className="rounded-lg border border-blue-200 bg-blue-50/35 p-4 text-xs space-y-2">
                  <p className="font-semibold text-[#1D4ED8] flex items-center gap-1.5"><Bot className="h-4 w-4" /> AI-Generated Result</p>
                  {c.aiAssessment ? (
                    <>
                      <p><strong>Classification:</strong> {c.aiAssessment.classification}</p>
                      <p><strong>Severity / Emergency:</strong> {c.aiAssessment.severity} · {c.aiAssessment.isEmergency ? 'Emergency Flagged' : 'Standard'}</p>
                      <p><strong>Recommended Action:</strong> {c.aiAssessment.recommendedAction}</p>
                      {c.aiAssessment.recommendedTechnicianName && <p><strong>Suggested Tech:</strong> {c.aiAssessment.recommendedTechnicianName}</p>}
                      {c.aiAssessment.safetyInstructions && (
                        <div className="rounded border border-red-200 bg-[#FEF2F2] p-2.5 text-red-900 flex gap-1.5">
                          <ShieldAlert className="h-4 w-4 shrink-0 text-[#DC2626]" />
                          <span>{c.aiAssessment.safetyInstructions}</span>
                        </div>
                      )}
                      <p className="text-[11px] text-[#64748B] flex items-center gap-1"><Clock className="h-3 w-3" /> {formatDateTime(c.aiAssessment.analyzedAt)}</p>
                    </>
                  ) : (
                    <p className="py-4 text-[#64748B]">
                      {c.aiAssessmentStatus === 'pending' ? 'Waiting for backend AI agent assessment…' : 'AI assessment unavailable for this ticket.'}
                    </p>
                  )}
                </div>

                <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-4 text-xs space-y-2">
                  <p className="font-semibold text-[#0F172A]">Manager Operational Decision</p>
                  <p><strong>Reviewed:</strong> {c.managerDecision?.reviewed ? 'Yes' : 'Awaiting Review'}</p>
                  <p><strong>Current Status:</strong> <StatusBadge status={c.status} /></p>
                  <p><strong>Assigned Technician:</strong> {c.assignedTechnicianName || 'Unassigned'}</p>
                  <p><strong>Escalated to Owner:</strong> {c.managerDecision?.escalatedToOwner ? 'Yes' : 'No'}</p>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
