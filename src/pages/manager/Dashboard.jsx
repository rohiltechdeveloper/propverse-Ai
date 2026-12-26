import {
  AlertOctagon,
  ArrowRight,
  Building2,
  CheckCircle2,
  CheckSquare,
  ClipboardList,
  DoorOpen,
  HardHat,
  MessageSquareWarning,
  Sparkles,
  Users,
  Wrench,
} from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ChartCard } from '../../components/common/ChartCard';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { StatCard } from '../../components/common/StatCard';
import { StatusBadge } from '../../components/common/StatusBadge';
import { APPROVAL_TYPES } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerService } from '../../services/managerService';
import { formatCurrency, formatDate, formatRelativeTime } from '../../utils/formatters';

export function Dashboard() {
  const navigate = useNavigate();
  const { data, loading, error, refetch } = useAsyncData(
    () => managerService.getDashboardOverview(),
    []
  );

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader title="Operations Dashboard" subtitle="Daily operations across assigned multi-owner properties." />
        <LoadingSkeleton variant="cards" count={8} />
        <LoadingSkeleton variant="table" count={5} />
      </div>
    );
  }

  if (error || !data) {
    return <ErrorState title="Unable to load Manager Dashboard" message={error} onRetry={refetch} />;
  }

  const {
    kpis,
    properties,
    complaintOverview,
    dailyOps,
    technicians,
    pendingApprovals,
    aiInsightsPreview,
    recentActivity,
  } = data;

  const tierChartData = [
    { name: 'Critical (T1)', value: complaintOverview.critical, color: '#DC2626' },
    { name: 'Urgent (T2)', value: complaintOverview.urgent, color: '#F59E0B' },
    { name: 'Routine (T3)', value: complaintOverview.routine, color: '#16A34A' },
  ];

  const statusChartData = [
    { name: 'Awaiting Review', count: complaintOverview.awaitingReview, color: '#F59E0B' },
    { name: 'In Progress', count: complaintOverview.inProgress, color: '#2563EB' },
    { name: 'Resolved', count: complaintOverview.resolved, color: '#16A34A' },
  ];

  const availableTechs = technicians.filter((t) => t.availability === 'Available').length;
  const assignedTechs = technicians.filter((t) => t.activeJobCount > 0).length;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Property Manager Dashboard"
        subtitle="Multi-owner operational command center — track complaints, technicians, repairs, and pending owner approvals."
        actions={
          <>
            <Link to="/manager/complaints" className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-semibold text-[#0F172A] hover:bg-slate-50">
              <MessageSquareWarning className="h-4 w-4 text-[#64748B]" />
              Complaint Inbox
            </Link>
            <Link to="/manager/approvals" className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8]">
              <CheckSquare className="h-4 w-4" />
              Request Owner Approval
            </Link>
          </>
        }
      />

      {/* 8 KPI Cards */}
      <section aria-label="Manager KPIs" className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard title="Assigned Properties" value={kpis.totalProperties} subtitle="Across multiple property owners" icon={Building2} accent="blue" onClick={() => navigate('/manager/properties')} />
        <StatCard title="Total Units Managed" value={kpis.totalUnits} subtitle="Units in assigned buildings" icon={DoorOpen} accent="blue" onClick={() => navigate('/manager/units')} />
        <StatCard title="Active Tenants" value={kpis.activeTenants} subtitle="Registered resident accounts" icon={Users} accent="green" onClick={() => navigate('/manager/tenants')} />
        <StatCard title="Open Complaints" value={kpis.openComplaints} subtitle="Requiring triage or tracking" icon={MessageSquareWarning} accent="amber" onClick={() => navigate('/manager/complaints')} />
        <StatCard title="Critical Complaints" value={kpis.criticalComplaints} subtitle="Tier 1 safety priority" icon={AlertOctagon} accent="red" alertHighlight={kpis.criticalComplaints > 0} onClick={() => navigate('/manager/complaints?tier=tier_1')} />
        <StatCard title="Active Repair Jobs" value={kpis.activeRepairs} subtitle="Assigned / in progress / awaiting" icon={Wrench} accent="blue" onClick={() => navigate('/manager/repairs')} />
        <StatCard title="Pending Owner Approvals" value={kpis.pendingApprovals} subtitle="Waiting for owner decision" icon={CheckSquare} accent="amber" onClick={() => navigate('/manager/approvals')} />
        <StatCard title="Completed Repairs" value={kpis.completedRepairs} subtitle="Completed or verified jobs" icon={CheckCircle2} accent="green" onClick={() => navigate('/manager/repairs')} />
      </section>

      {/* C. Daily Operations Strip */}
      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-base font-semibold text-[#0F172A]">Daily Operations Queue</h2>
          <Link to="/manager/repairs" className="text-xs font-semibold text-[#2563EB] hover:underline">Open Repair Tracking</Link>
        </div>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <button type="button" onClick={() => navigate('/manager/complaints')} className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5 text-left hover:border-[#2563EB]">
            <p className="text-xs text-[#64748B]">New / Unreviewed Complaints</p>
            <p className="mt-1 text-2xl font-semibold text-[#0F172A] tabular-nums">{dailyOps.newComplaints}</p>
          </button>
          <button type="button" onClick={() => navigate('/manager/repairs')} className="rounded-lg border border-amber-200 bg-amber-50/50 p-3.5 text-left hover:border-amber-400">
            <p className="text-xs text-amber-800">Needs Technician Assignment</p>
            <p className="mt-1 text-2xl font-semibold text-amber-900 tabular-nums">{dailyOps.needingAssignment}</p>
          </button>
          <button type="button" onClick={() => navigate('/manager/repairs')} className="rounded-lg border border-blue-200 bg-blue-50/50 p-3.5 text-left hover:border-[#2563EB]">
            <p className="text-xs text-blue-800">Repairs In Progress</p>
            <p className="mt-1 text-2xl font-semibold text-[#1D4ED8] tabular-nums">{dailyOps.inProgress}</p>
          </button>
          <button type="button" onClick={() => navigate('/manager/repairs')} className="rounded-lg border border-emerald-200 bg-emerald-50/50 p-3.5 text-left hover:border-emerald-400">
            <p className="text-xs text-emerald-800">Awaiting Verification</p>
            <p className="mt-1 text-2xl font-semibold text-emerald-900 tabular-nums">{dailyOps.awaitingVerification}</p>
          </button>
        </div>
      </section>

      {/* B. Complaint Overview Charts */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard title="Complaints by AI Tier" subtitle="Critical, Urgent, and Routine distribution">
          <div className="grid grid-cols-1 items-center gap-4 sm:grid-cols-2">
            <div className="h-52 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie data={tierChartData} dataKey="value" nameKey="name" innerRadius={48} outerRadius={74} paddingAngle={3}>
                    {tierChartData.map((d) => <Cell key={d.name} fill={d.color} />)}
                  </Pie>
                  <Tooltip contentStyle={{ borderRadius: '8px', border: '1px solid #E2E8F0', fontSize: '12px' }} />
                </PieChart>
              </ResponsiveContainer>
            </div>
            <div className="space-y-2.5 text-xs">
              {tierChartData.map((d) => (
                <div key={d.name} className="flex items-center justify-between rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2">
                  <span className="inline-flex items-center gap-2 font-medium text-[#0F172A]">
                    <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: d.color }} />
                    {d.name}
                  </span>
                  <span className="font-semibold text-[#0F172A] tabular-nums">{d.value}</span>
                </div>
              ))}
            </div>
          </div>
        </ChartCard>

        <ChartCard title="Complaints by Workflow Stage" subtitle="Awaiting review, active progress, and resolved">
          <div className="h-52 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={statusChartData} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                <XAxis dataKey="name" tick={{ fontSize: 11, fill: '#64748B' }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#64748B' }} />
                <Tooltip contentStyle={{ borderRadius: '8px', border: '1px solid #E2E8F0', fontSize: '12px' }} />
                <Bar dataKey="count" radius={[4, 4, 0, 0]} barSize={40}>
                  {statusChartData.map((entry) => <Cell key={entry.name} fill={entry.color} />)}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>
      </div>

      {/* A. Assigned Properties Overview */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-[#0F172A]">Assigned Properties Overview</h2>
          <Link to="/manager/properties" className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:underline">
            View all properties <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
          {properties.map((p) => (
            <Link
              key={p.id}
              to={`/manager/properties/${p.id}`}
              className="group overflow-hidden rounded-xl border border-[#E2E8F0] bg-white shadow-xs hover:border-[#2563EB]/50 transition-colors"
            >
              <img src={p.imageUrl} alt={p.name} className="h-28 w-full object-cover border-b border-[#E2E8F0]" />
              <div className="p-4 space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h3 className="truncate text-sm font-semibold text-[#0F172A] group-hover:text-[#2563EB]">{p.name}</h3>
                    <p className="truncate text-[11px] text-[#64748B]">ID #{p.id} · {p.district} · Owner: {p.ownerName}</p>
                  </div>
                </div>
                <div className="grid grid-cols-3 gap-1.5 rounded-lg bg-[#F8FAFC] p-2 text-center text-[11px]">
                  <div><p className="text-[#64748B]">Occ</p><p className="font-semibold text-[#0F172A]">{p.occupiedUnits}</p></div>
                  <div><p className="text-[#64748B]">Vacant</p><p className="font-semibold text-[#0F172A]">{p.vacantUnits}</p></div>
                  <div><p className="text-[#64748B]">Open</p><p className="font-semibold text-[#DC2626]">{p.openComplaintsCount}</p></div>
                </div>
                <div className="flex items-center justify-between pt-0.5">
                  <StatusBadge status={p.maintenanceStatus === 'Healthy' ? 'Good' : p.maintenanceStatus === 'Watchlist' ? 'Fair' : 'Attention Required'} labelOverride={p.maintenanceStatus} />
                  <span className="text-[11px] font-semibold text-[#0F172A]">{p.healthScore}%</span>
                </div>
              </div>
            </Link>
          ))}
        </div>
      </section>

      {/* D. Technician Overview & E. Owner Approval Requests */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4 lg:col-span-5">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <HardHat className="h-4 w-4 text-[#2563EB]" />
              <h2 className="text-base font-semibold text-[#0F172A]">Technician Overview</h2>
            </div>
            <Link to="/manager/technicians" className="text-xs font-semibold text-[#2563EB] hover:underline">Directory</Link>
          </div>
          <div className="grid grid-cols-2 gap-3 text-xs">
            <div className="rounded-lg bg-emerald-50 border border-emerald-100 p-3">
              <p className="text-emerald-700">Available</p>
              <p className="text-xl font-semibold text-emerald-900">{availableTechs}</p>
            </div>
            <div className="rounded-lg bg-blue-50 border border-blue-100 p-3">
              <p className="text-[#2563EB]">Currently Assigned</p>
              <p className="text-xl font-semibold text-[#1D4ED8]">{assignedTechs}</p>
            </div>
          </div>
          <div className="divide-y divide-[#E2E8F0]">
            {technicians.slice(0, 4).map((t) => (
              <div key={t.id} className="flex items-center justify-between py-2.5 text-xs">
                <div>
                  <p className="font-semibold text-[#0F172A]">{t.name}</p>
                  <p className="text-[#64748B]">{t.specialty}</p>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-[#64748B]">{t.activeJobCount} active</span>
                  <StatusBadge status={t.availability === 'Available' ? 'Active' : t.availability === 'On Job' ? 'in_progress' : 'submitted'} labelOverride={t.availability} />
                </div>
              </div>
            ))}
          </div>
        </section>

        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4 lg:col-span-7">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-[#0F172A]">Owner Approval Requests</h2>
            <Link to="/manager/approvals" className="text-xs font-semibold text-[#2563EB] hover:underline">Manage All</Link>
          </div>
          <div className="divide-y divide-[#E2E8F0]">
            {pendingApprovals.length === 0 ? (
              <p className="py-6 text-center text-xs text-[#64748B]">No pending owner approval requests.</p>
            ) : (
              pendingApprovals.map((apr) => (
                <div key={apr.id} className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between text-xs">
                  <div>
                    <p className="font-semibold text-[#0F172A]">{apr.title}</p>
                    <p className="text-[#64748B]">
                      {apr.propertyName} · {APPROVAL_TYPES[apr.requestType] || apr.requestType} · {formatDate(apr.submittedAt)}
                    </p>
                  </div>
                  <div className="flex items-center gap-2.5 shrink-0">
                    {apr.requestedAmount && <span className="font-semibold text-[#0F172A]">{formatCurrency(apr.requestedAmount)}</span>}
                    <StatusBadge status={apr.status} />
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      </div>

      {/* F. AI Maintenance Insights & G. Recent Activity */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3 lg:col-span-7">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-[#2563EB]" />
              <h2 className="text-base font-semibold text-[#0F172A]">AI Maintenance Insights</h2>
            </div>
            <Link to="/manager/ai-insights" className="text-xs font-semibold text-[#2563EB] hover:underline">View All</Link>
          </div>
          {aiInsightsPreview.predictiveAlerts.slice(0, 2).map((alert) => (
            <div key={alert.id} className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-[#0F172A]">{alert.assetName} — {alert.propertyName}</span>
                <StatusBadge status={alert.riskLevel} />
              </div>
              <p className="mt-1 text-[#64748B]">{alert.predictedIssue}</p>
            </div>
          ))}
          {aiInsightsPreview.repeatedComplaints.slice(0, 1).map((rc) => (
            <div key={rc.id} className="rounded-lg border border-amber-200 bg-amber-50/50 p-3.5 text-xs">
              <p className="font-semibold text-[#0F172A]">Repeated Issue: {rc.issue} ({rc.frequency})</p>
              <p className="mt-1 text-[#64748B]">{rc.propertyName} · {rc.area}</p>
            </div>
          ))}
        </section>

        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3 lg:col-span-5">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-[#0F172A]">Recent Activity</h2>
            <ClipboardList className="h-4 w-4 text-[#64748B]" />
          </div>
          <div className="space-y-2.5">
            {recentActivity.map((act) => (
              <button key={act.id} type="button" onClick={() => act.route && navigate(act.route)} className="flex w-full items-start justify-between gap-2 rounded-lg p-2 text-left hover:bg-slate-50">
                <div className="min-w-0">
                  <p className="truncate text-xs font-semibold text-[#0F172A]">{act.title}</p>
                  <p className="truncate text-[11px] text-[#64748B]">{act.description}</p>
                </div>
                <span className="shrink-0 text-[10px] text-[#64748B]">{formatRelativeTime(act.timestamp)}</span>
              </button>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
