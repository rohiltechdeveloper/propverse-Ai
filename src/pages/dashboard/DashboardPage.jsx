import { useState } from 'react';
import {
  AlertOctagon,
  ArrowRight,
  Building2,
  CheckCircle2,
  CheckSquare,
  ClipboardList,
  Clock,
  HeartPulse,
  Home,
  MessageSquareWarning,
  Sparkles,
  UserCheck,
  UserCog,
  Wrench,
} from 'lucide-react';
import { Link, useNavigate, useOutletContext } from 'react-router-dom';
import { toast } from 'sonner';
import { ConfirmationDialog } from '../../components/common/ConfirmationDialog';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { StatCard } from '../../components/common/StatCard';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { ComplaintTierChart } from '../../components/dashboard/ComplaintTierChart';
import { MaintenanceActivityChart } from '../../components/dashboard/MaintenanceActivityChart';
import { useAsyncData } from '../../hooks/useAsyncData';
import { approvalService } from '../../services/approvalService';
import { reportService } from '../../services/reportService';
import { formatCurrency, formatDate, formatRelativeTime } from '../../utils/formatters';

const ACTIVITY_ICON_MAP = {
  complaint_submitted: MessageSquareWarning,
  technician_assigned: UserCheck,
  repair_completed: CheckCircle2,
  approval_requested: CheckSquare,
  manager_assigned: UserCog,
  property_updated: Building2,
};

export function DashboardPage() {
  const navigate = useNavigate();
  const outletCtx = useOutletContext();
  const { data, loading, error, refetch } = useAsyncData(
    () => reportService.getDashboardOverview(),
    []
  );

  const [approvalAction, setApprovalAction] = useState(null);
  const [submittingDecision, setSubmittingDecision] = useState(false);

  const handleConfirmApproval = async (comment) => {
    if (!approvalAction) return;
    setSubmittingDecision(true);
    try {
      await approvalService.submitApprovalDecision(approvalAction.item.id, {
        decision: approvalAction.decision,
        comment,
      });
      toast.success(
        approvalAction.decision === 'approved'
          ? `Approved ${approvalAction.item.id}`
          : `Rejected ${approvalAction.item.id}`
      );
      setApprovalAction(null);
      await refetch();
      outletCtx?.refreshShellMetadata?.();
    } catch (err) {
      toast.error(err?.message || 'Unable to process approval decision.');
    } finally {
      setSubmittingDecision(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader
          title="Owner Overview"
          subtitle="Portfolio maintenance, active complaints, and pending owner decisions."
        />
        <LoadingSkeleton variant="cards" count={6} />
        <LoadingSkeleton variant="table" count={5} />
      </div>
    );
  }

  if (error || !data) {
    return (
      <ErrorState
        title="Unable to load Owner Dashboard"
        message={error}
        onRetry={refetch}
      />
    );
  }

  const {
    kpis,
    tierDistribution,
    monthlyActivity,
    recentComplaints,
    pendingApprovals,
    aiInsightsPreview,
    recentActivity,
  } = data;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Owner Portfolio Overview"
        subtitle="Real-time maintenance telemetry, AI triage summaries, and repair approvals across your assigned properties."
        actions={
          <>
            <Link
              to="/owner/properties"
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-semibold text-[#0F172A] shadow-xs hover:bg-slate-50"
            >
              <Building2 className="h-4 w-4 text-[#64748B]" />
              View Properties
            </Link>
            <Link
              to="/owner/complaints"
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-[#1D4ED8]"
            >
              <MessageSquareWarning className="h-4 w-4" />
              View All Complaints
            </Link>
          </>
        }
      />

      {/* Portfolio Owner KPI Cards */}
      <section aria-label="Portfolio KPIs" className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          title="Properties Owned"
          value={kpis.totalProperties}
          subtitle="Assigned owner portfolio"
          icon={Building2}
          accent="blue"
          onClick={() => navigate('/owner/properties')}
        />
        <StatCard
          title="Total Units"
          value={kpis.totalUnits}
          subtitle={`${kpis.occupiedUnits} occupied · ${kpis.vacantUnits} vacant (${kpis.occupancyRate}%)`}
          icon={Home}
          accent="green"
          onClick={() => navigate('/owner/properties')}
        />
        <StatCard
          title="Active Managers"
          value={kpis.activeManagers}
          subtitle="Managing daily operations"
          icon={UserCog}
          accent="blue"
          onClick={() => navigate('/owner/managers')}
        />
        <StatCard
          title="Maintenance Health"
          value={`${kpis.maintenanceHealthScore}%`}
          subtitle={`Status: ${kpis.maintenanceHealthStatus}`}
          icon={HeartPulse}
          accent={
            kpis.maintenanceHealthScore >= 85
              ? 'green'
              : kpis.maintenanceHealthScore >= 70
                ? 'amber'
                : 'red'
          }
          onClick={() => navigate('/owner/reports')}
        />
        <StatCard
          title="Open Complaints"
          value={kpis.openComplaints}
          subtitle="Monitored maintenance tickets"
          icon={MessageSquareWarning}
          accent="amber"
          onClick={() => navigate('/owner/complaints')}
        />
        <StatCard
          title="Critical Complaints"
          value={kpis.criticalComplaints}
          subtitle="Tier 1 safety / SLA priority"
          icon={AlertOctagon}
          accent="red"
          alertHighlight={kpis.criticalComplaints > 0}
          onClick={() => navigate('/owner/complaints?tier=tier_1')}
        />
        <StatCard
          title="Pending Approvals"
          value={kpis.pendingApprovals}
          subtitle="Owner decisions awaiting review"
          icon={CheckSquare}
          accent="amber"
          onClick={() => navigate('/owner/approvals')}
        />
        <StatCard
          title="Active Repairs"
          value={kpis.activeRepairs}
          subtitle="Coordinated by managers"
          icon={Wrench}
          accent="blue"
          onClick={() => navigate('/owner/repairs')}
        />
      </section>

      {/* Section 1 & 2: Charts */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ComplaintTierChart data={tierDistribution} />
        <MaintenanceActivityChart data={monthlyActivity} />
      </div>

      {/* Section 3 & 4: Recent Complaints & Pending Approvals */}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <section className="rounded-xl border border-[#E2E8F0] bg-white shadow-xs xl:col-span-7">
          <div className="flex items-center justify-between border-b border-[#E2E8F0] px-5 py-4">
            <div>
              <h2 className="text-base font-semibold text-[#0F172A]">Recent Complaints</h2>
              <p className="text-xs text-[#64748B]">Latest tenant maintenance reports triaged by PROPVERSE AI</p>
            </div>
            <Link
              to="/owner/complaints"
              className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8]"
            >
              View all <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-[#E2E8F0] text-left text-xs">
              <thead className="bg-[#F8FAFC] text-[11px] font-semibold uppercase tracking-wide text-[#64748B]">
                <tr>
                  <th className="px-4 py-3">Complaint ID</th>
                  <th className="px-4 py-3">Property</th>
                  <th className="px-4 py-3">Issue</th>
                  <th className="px-4 py-3">Tier</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Date</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {recentComplaints.map((item) => (
                  <tr
                    key={item.id}
                    onClick={() => navigate(`/owner/complaints/${item.id}`)}
                    className="cursor-pointer hover:bg-slate-50"
                  >
                    <td className="px-4 py-3 font-semibold text-[#2563EB] whitespace-nowrap">
                      {item.id}
                    </td>
                    <td className="px-4 py-3 text-[#0F172A] whitespace-nowrap">
                      {item.propertyName}
                    </td>
                    <td className="px-4 py-3 max-w-xs truncate text-[#0F172A]">
                      {item.title}
                    </td>
                    <td className="px-4 py-3">
                      <TierBadge tier={item.tier} compact />
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={item.status} />
                    </td>
                    <td className="px-4 py-3 text-[#64748B] whitespace-nowrap">
                      {formatDate(item.submittedAt)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="rounded-xl border border-[#E2E8F0] bg-white shadow-xs xl:col-span-5">
          <div className="flex items-center justify-between border-b border-[#E2E8F0] px-5 py-4">
            <div>
              <h2 className="text-base font-semibold text-[#0F172A]">Pending Approvals</h2>
              <p className="text-xs text-[#64748B]">Cost estimates requiring owner review</p>
            </div>
            <Link
              to="/owner/approvals"
              className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8]"
            >
              Manage all <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          <div className="divide-y divide-[#E2E8F0]">
            {pendingApprovals.length === 0 ? (
              <div className="px-5 py-10 text-center text-xs text-[#64748B]">
                No pending approvals right now.
              </div>
            ) : (
              pendingApprovals.map((apr) => (
                <div key={apr.id} className="p-4 space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold text-[#0F172A]">
                        {apr.title}
                      </p>
                      <p className="text-xs text-[#64748B]">
                        {apr.propertyName} · <span className="font-medium text-[#0F172A]">{formatCurrency(apr.estimatedAmount)}</span>
                      </p>
                    </div>
                    <TierBadge tier={apr.priority} compact />
                  </div>
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <button
                      type="button"
                      onClick={() => setApprovalAction({ item: apr, decision: 'approved' })}
                      className="rounded-md bg-[#2563EB] px-2.5 py-1.5 text-xs font-medium text-white hover:bg-[#1D4ED8]"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      onClick={() => setApprovalAction({ item: apr, decision: 'rejected' })}
                      className="rounded-md border border-red-200 bg-white px-2.5 py-1.5 text-xs font-medium text-[#DC2626] hover:bg-red-50"
                    >
                      Reject
                    </button>
                    <Link
                      to={`/owner/approvals?selected=${apr.id}`}
                      className="ml-auto text-xs font-medium text-[#64748B] hover:text-[#2563EB]"
                    >
                      View Details
                    </Link>
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      </div>

      {/* Section 5 & 6: AI Maintenance Insights & Recent Activity */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs lg:col-span-7">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-[#2563EB]" />
              <h2 className="text-base font-semibold text-[#0F172A]">AI Maintenance Insights</h2>
            </div>
            <Link
              to="/owner/ai-insights"
              className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8]"
            >
              Full AI insights <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          <div className="space-y-3">
            {aiInsightsPreview?.predictiveAlerts?.map((alert) => (
              <div
                key={alert.id}
                className="flex flex-col gap-2 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-xs font-semibold text-[#0F172A]">
                      {alert.assetName}
                    </p>
                    <StatusBadge status={alert.riskLevel} />
                  </div>
                  <p className="mt-1 text-xs text-[#64748B]">
                    {alert.propertyName} — {alert.predictedIssue}
                  </p>
                </div>
                {alert.dueDate && (
                  <span className="shrink-0 inline-flex items-center gap-1 text-[11px] font-medium text-[#64748B]">
                    <Clock className="h-3 w-3" />
                    Inspect by {formatDate(alert.dueDate)}
                  </span>
                )}
              </div>
            ))}

            {aiInsightsPreview?.repeatedComplaints?.map((rc) => (
              <div
                key={rc.id}
                className="rounded-lg border border-amber-200 bg-amber-50/50 p-3.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-semibold text-[#0F172A]">
                    Repeated Pattern: {rc.issue}
                  </p>
                  <span className="rounded bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                    {rc.frequency}
                  </span>
                </div>
                <p className="mt-1 text-xs text-[#64748B]">
                  {rc.propertyName} ({rc.unitOrArea}) — {rc.suggestedAction}
                </p>
              </div>
            ))}
          </div>
        </section>

        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs lg:col-span-5">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold text-[#0F172A]">Recent Activity</h2>
              <p className="text-xs text-[#64748B]">Audit stream across complaints & repairs</p>
            </div>
            <ClipboardList className="h-4 w-4 text-[#64748B]" />
          </div>

          <div className="space-y-3.5">
            {recentActivity.map((act) => {
              const Icon = ACTIVITY_ICON_MAP[act.type] || ClipboardList;
              return (
                <button
                  key={act.id}
                  type="button"
                  onClick={() => act.route && navigate(act.route)}
                  className="flex w-full items-start gap-3 rounded-lg p-2 text-left transition-colors hover:bg-slate-50"
                >
                  <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] text-[#2563EB]">
                    <Icon className="h-4 w-4" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <p className="truncate text-xs font-semibold text-[#0F172A]">
                        {act.title}
                      </p>
                      <span className="shrink-0 text-[11px] text-[#64748B]">
                        {formatRelativeTime(act.timestamp)}
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs text-[#64748B] line-clamp-2">
                      {act.description}
                    </p>
                  </div>
                </button>
              );
            })}
          </div>
        </section>
      </div>

      <ConfirmationDialog
        open={Boolean(approvalAction)}
        title={
          approvalAction?.decision === 'approved'
            ? `Approve ${approvalAction?.item?.id}?`
            : `Reject ${approvalAction?.item?.id}?`
        }
        description={
          approvalAction
            ? `${approvalAction.item.title} (${formatCurrency(approvalAction.item.estimatedAmount)}) at ${approvalAction.item.propertyName}.`
            : ''
        }
        confirmLabel={
          approvalAction?.decision === 'approved' ? 'Confirm Approval' : 'Confirm Rejection'
        }
        variant={approvalAction?.decision === 'approved' ? 'primary' : 'danger'}
        commentRequired={approvalAction?.decision === 'rejected'}
        commentLabel={
          approvalAction?.decision === 'rejected' ? 'Rejection Reason' : 'Approval Note (Optional)'
        }
        loading={submittingDecision}
        onCancel={() => setApprovalAction(null)}
        onConfirm={handleConfirmApproval}
      />
    </div>
  );
}
