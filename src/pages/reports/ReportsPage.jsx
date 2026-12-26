import { useMemo, useState } from 'react';
import {
  CheckCircle2,
  Download,
  HeartPulse,
  Info,
  MessageSquareWarning,
  Repeat,
  UserCog,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { toast } from 'sonner';
import { ChartCard } from '../../components/common/ChartCard';
import { DateRangeFilter } from '../../components/common/DateRangeFilter';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { PropertySelector } from '../../components/common/PropertySelector';
import { StatCard } from '../../components/common/StatCard';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { useAsyncData } from '../../hooks/useAsyncData';
import { reportService } from '../../services/reportService';
import { exportToCsv, formatDate } from '../../utils/formatters';

export function ReportsPage() {
  const [propertyId, setPropertyId] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');

  const { data, loading, error, refetch } = useAsyncData(
    () => reportService.getMaintenanceReports({ propertyId, dateFrom, dateTo }),
    [propertyId, dateFrom, dateTo]
  );

  const metrics = useMemo(() => {
    if (!data) return null;
    const {
      complaints = [],
      repairs = [],
      records = [],
      properties = [],
      propertyHealth = [],
      repeatedComplaints = [],
    } = data;

    const completedRepairs = repairs.filter((r) =>
      ['completed', 'awaiting_verification', 'verified'].includes(r.status)
    ).length;
    const completionRate = repairs.length
      ? Math.round((completedRepairs / repairs.length) * 100)
      : 0;

    const avgHealthScore = propertyHealth.length
      ? Math.round(
          propertyHealth.reduce((sum, p) => sum + (p.healthScore || 0), 0) /
            propertyHealth.length
        )
      : 0;

    const byPropertyTier = properties
      .filter((p) => propertyId === 'all' || p.id === propertyId)
      .map((p) => {
        const pComplaints = complaints.filter((c) => c.propertyId === p.id);
        return {
          property: p.name.length > 18 ? `${p.name.slice(0, 17)}…` : p.name,
          tier_1: pComplaints.filter((c) => c.tier === 'tier_1').length,
          tier_2: pComplaints.filter((c) => c.tier === 'tier_2').length,
          tier_3: pComplaints.filter((c) => c.tier === 'tier_3').length,
        };
      });

    const preventiveCount = records.filter((r) => r.recordType === 'Preventive').length;
    const reactiveCount = records.filter((r) => r.recordType !== 'Preventive').length;
    const maintenanceMix = [
      { name: 'Preventive', value: preventiveCount, color: '#16A34A' },
      { name: 'Reactive / Corrective', value: reactiveCount, color: '#2563EB' },
    ];

    return {
      totalComplaints: complaints.length,
      avgHealthScore,
      completionRate,
      repeatedPatternsCount: repeatedComplaints.length,
      byPropertyTier,
      maintenanceMix,
    };
  }, [data, propertyId]);

  const handleExportCsv = () => {
    if (!data) return;
    const rows = data.complaints || [];
    if (rows.length === 0) {
      toast.info('No filtered complaint records available to export.');
      return;
    }

    // Operational maintenance CSV only — no rental or financial columns
    exportToCsv(
      `propverse-maintenance-analytics-${new Date().toISOString().slice(0, 10)}.csv`,
      [
        { key: 'id', label: 'Complaint ID' },
        { key: 'propertyName', label: 'Property' },
        { key: 'unitNumber', label: 'Unit' },
        { key: 'category', label: 'Category' },
        { key: 'tier', label: 'AI Tier' },
        { key: 'status', label: 'Status' },
        { key: 'assignedTechnicianName', label: 'Assigned Technician' },
        {
          key: 'submittedAt',
          label: 'Submitted Date',
          accessor: (r) => formatDate(r.submittedAt),
        },
      ],
      rows
    );
    toast.success(`Exported ${rows.length} maintenance records to CSV`);
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader
          title="Reports & Analytics"
          subtitle="Property health, complaint trends, repair completion, repeated issues, and manager activity."
        />
        <LoadingSkeleton variant="cards" count={4} />
        <LoadingSkeleton variant="table" count={5} />
      </div>
    );
  }

  if (error || !data || !metrics) {
    return (
      <ErrorState
        title="Unable to load Reports & Analytics"
        message={error}
        onRetry={refetch}
      />
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Reports & Analytics"
        subtitle="Operational insights focused on property health, maintenance history, repair completion, and Property Manager activity."
        badge={
          data.isSampleData ? (
            <span className="rounded-md border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-xs font-medium text-[#2563EB]">
              Sample Operational Metrics
            </span>
          ) : null
        }
        actions={
          <button
            type="button"
            onClick={handleExportCsv}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-semibold text-white shadow-xs hover:bg-[#1D4ED8]"
          >
            <Download className="h-4 w-4" />
            Export Filtered CSV
          </button>
        }
      />

      {data.isSampleData && (
        <div className="flex items-center gap-2 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-2.5 text-xs text-blue-900">
          <Info className="h-4 w-4 shrink-0 text-[#2563EB]" />
          <span>
            Operational maintenance reporting only. Rental income, rent collection, and accounting reports are intentionally excluded from PROPVERSE AI Owner Portal.
          </span>
        </div>
      )}

      {/* Filter Bar */}
      <div className="flex flex-wrap items-end justify-between gap-4 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs">
        <div className="flex flex-wrap items-end gap-4">
          <PropertySelector
            properties={data.properties || []}
            value={propertyId}
            onChange={setPropertyId}
            className="w-full sm:w-64"
          />
          <DateRangeFilter
            dateFrom={dateFrom}
            dateTo={dateTo}
            onDateFromChange={setDateFrom}
            onDateToChange={setDateTo}
          />
        </div>
        {(propertyId !== 'all' || dateFrom || dateTo) && (
          <button
            type="button"
            onClick={() => {
              setPropertyId('all');
              setDateFrom('');
              setDateTo('');
            }}
            className="h-9 rounded-lg border border-[#E2E8F0] bg-white px-3 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
          >
            Reset Scope
          </button>
        )}
      </div>

      {/* Operational KPI Summary Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          title="Avg Property Health"
          value={`${metrics.avgHealthScore}%`}
          subtitle="Across selected owned properties"
          icon={HeartPulse}
          accent={
            metrics.avgHealthScore >= 85
              ? 'green'
              : metrics.avgHealthScore >= 70
                ? 'amber'
                : 'red'
          }
        />
        <StatCard
          title="Filtered Complaints"
          value={metrics.totalComplaints}
          subtitle="Within active date & property scope"
          icon={MessageSquareWarning}
          accent="blue"
        />
        <StatCard
          title="Repair Completion Rate"
          value={`${metrics.completionRate}%`}
          subtitle="Completed / verified out of active jobs"
          icon={CheckCircle2}
          accent="green"
        />
        <StatCard
          title="Repeated Issue Patterns"
          value={metrics.repeatedPatternsCount}
          subtitle="Recurring asset or riser issues"
          icon={Repeat}
          accent="amber"
        />
      </div>

      {/* Operational Charts Grid */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard
          title="Property Maintenance Health"
          subtitle="Maintenance condition score (0–100) per owned property"
        >
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={data.propertyHealth}
                margin={{ top: 6, right: 10, left: -18, bottom: 0 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                <XAxis
                  dataKey="name"
                  tick={{ fontSize: 10, fill: '#64748B' }}
                  tickFormatter={(val) => (val.length > 14 ? `${val.slice(0, 13)}…` : val)}
                />
                <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: '#64748B' }} />
                <Tooltip
                  formatter={(v) => [`${v}%`, 'Health Score']}
                  contentStyle={{ borderRadius: '8px', border: '1px solid #E2E8F0', fontSize: '12px' }}
                />
                <Bar dataKey="healthScore" name="Health Score (%)" radius={[4, 4, 0, 0]} barSize={28}>
                  {(data.propertyHealth || []).map((entry) => (
                    <Cell
                      key={entry.id}
                      fill={
                        entry.healthScore >= 85
                          ? '#16A34A'
                          : entry.healthScore >= 70
                            ? '#F59E0B'
                            : '#DC2626'
                      }
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Monthly Complaint Trends by Tier"
          subtitle="Critical, Urgent, and Routine ticket volume"
        >
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data.monthlyActivity} margin={{ top: 6, right: 10, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                <XAxis dataKey="month" tick={{ fontSize: 11, fill: '#64748B' }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#64748B' }} />
                <Tooltip contentStyle={{ borderRadius: '8px', border: '1px solid #E2E8F0', fontSize: '12px' }} />
                <Legend wrapperStyle={{ fontSize: '12px' }} />
                <Line type="monotone" dataKey="criticalCount" name="Critical" stroke="#DC2626" strokeWidth={2} />
                <Line type="monotone" dataKey="urgentCount" name="Urgent" stroke="#F59E0B" strokeWidth={2} />
                <Line type="monotone" dataKey="routineCount" name="Routine" stroke="#16A34A" strokeWidth={2} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Complaints by Property & Tier"
          subtitle="Filtered complaint distribution per owned property"
        >
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={metrics.byPropertyTier} margin={{ top: 6, right: 10, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                <XAxis dataKey="property" tick={{ fontSize: 10, fill: '#64748B' }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#64748B' }} />
                <Tooltip contentStyle={{ borderRadius: '8px', border: '1px solid #E2E8F0', fontSize: '12px' }} />
                <Legend wrapperStyle={{ fontSize: '12px' }} />
                <Bar dataKey="tier_1" stackId="a" name="Critical" fill="#DC2626" />
                <Bar dataKey="tier_2" stackId="a" name="Urgent" fill="#F59E0B" />
                <Bar dataKey="tier_3" stackId="a" name="Routine" fill="#16A34A" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard
          title="Preventive vs Reactive Maintenance"
          subtitle="Ratio based on filtered maintenance passport records"
        >
          <div className="grid grid-cols-1 items-center gap-4 sm:grid-cols-2">
            <div className="h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={metrics.maintenanceMix}
                    dataKey="value"
                    nameKey="name"
                    innerRadius={48}
                    outerRadius={76}
                    paddingAngle={4}
                  >
                    {metrics.maintenanceMix.map((entry) => (
                      <Cell key={entry.name} fill={entry.color} />
                    ))}
                  </Pie>
                  <Tooltip contentStyle={{ borderRadius: '8px', border: '1px solid #E2E8F0', fontSize: '12px' }} />
                </PieChart>
              </ResponsiveContainer>
            </div>
            <div className="space-y-3">
              {metrics.maintenanceMix.map((m) => (
                <div key={m.name} className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3">
                  <div className="flex items-center gap-2 text-xs text-[#64748B]">
                    <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: m.color }} />
                    {m.name}
                  </div>
                  <p className="mt-1 text-lg font-semibold text-[#0F172A]">{m.value} records</p>
                </div>
              ))}
            </div>
          </div>
        </ChartCard>
      </div>

      {/* Property Manager Activity Summary */}
      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <UserCog className="h-4 w-4 text-[#2563EB]" />
            <div>
              <h2 className="text-base font-semibold text-[#0F172A]">
                Property Manager Activity
              </h2>
              <p className="text-xs text-[#64748B]">
                Operational coordination metrics across your assigned property managers (30 days)
              </p>
            </div>
          </div>
          <Link
            to="/owner/managers"
            className="text-xs font-semibold text-[#2563EB] hover:underline"
          >
            Manage Assignments
          </Link>
        </div>

        {!data.managerActivity || data.managerActivity.length === 0 ? (
          <EmptyState title="No manager activity logged for this property scope" />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-[#E2E8F0] text-left text-xs">
              <thead className="bg-[#F8FAFC] text-[11px] font-semibold uppercase text-[#64748B]">
                <tr>
                  <th className="px-4 py-3">Property Manager</th>
                  <th className="px-4 py-3">Agency / Company</th>
                  <th className="px-4 py-3">Assigned Properties</th>
                  <th className="px-4 py-3">Complaints Handled (30d)</th>
                  <th className="px-4 py-3">Repairs Coordinated</th>
                  <th className="px-4 py-3">Verifications</th>
                  <th className="px-4 py-3">Avg Response</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {data.managerActivity.map((mgr) => (
                  <tr key={mgr.id}>
                    <td className="px-4 py-3 font-semibold text-[#0F172A]">{mgr.name}</td>
                    <td className="px-4 py-3 text-[#64748B]">{mgr.company}</td>
                    <td className="px-4 py-3 font-medium text-[#0F172A]">{mgr.assignedPropertiesCount}</td>
                    <td className="px-4 py-3 font-medium text-[#0F172A]">{mgr.complaintsProcessed30d}</td>
                    <td className="px-4 py-3 font-medium text-[#0F172A]">{mgr.repairsCoordinated30d}</td>
                    <td className="px-4 py-3 font-medium text-[#0F172A]">{mgr.verificationsCompleted30d}</td>
                    <td className="px-4 py-3 text-[#64748B]">
                      {mgr.avgResponseHours ? `${mgr.avgResponseHours} hrs` : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Repeated Complaints Summary */}
      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3">
        <div className="flex items-center gap-2">
          <Repeat className="h-4 w-4 text-[#F59E0B]" />
          <h2 className="text-base font-semibold text-[#0F172A]">
            Repeated Complaints Detected ({data.repeatedComplaints?.length || 0})
          </h2>
        </div>
        {!data.repeatedComplaints || data.repeatedComplaints.length === 0 ? (
          <EmptyState title="No repeated complaints detected for selected scope" />
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            {data.repeatedComplaints.map((rc) => (
              <div key={rc.id} className="rounded-lg border border-amber-200 bg-amber-50/40 p-3.5 text-xs space-y-1">
                <span className="inline-block rounded bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                  {rc.frequency}
                </span>
                <p className="font-semibold text-[#0F172A]">{rc.issue}</p>
                <p className="text-[#64748B]">{rc.propertyName} — {rc.unitOrArea}</p>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Filtered Maintenance History Preview */}
      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3">
        <h2 className="text-base font-semibold text-[#0F172A]">
          Maintenance History Export Preview ({data.complaints.length})
        </h2>
        {data.complaints.length === 0 ? (
          <EmptyState title="No complaints in the selected filter range" />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-[#E2E8F0] text-left text-xs">
              <thead className="bg-[#F8FAFC] text-[11px] font-semibold uppercase text-[#64748B]">
                <tr>
                  <th className="px-4 py-3">ID</th>
                  <th className="px-4 py-3">Property</th>
                  <th className="px-4 py-3">Category</th>
                  <th className="px-4 py-3">Tier</th>
                  <th className="px-4 py-3">Status</th>
                  <th className="px-4 py-3">Technician</th>
                  <th className="px-4 py-3">Submitted</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {data.complaints.map((c) => (
                  <tr key={c.id}>
                    <td className="px-4 py-3 font-semibold text-[#2563EB]">{c.id}</td>
                    <td className="px-4 py-3 text-[#0F172A]">{c.propertyName}</td>
                    <td className="px-4 py-3 text-[#64748B]">{c.category}</td>
                    <td className="px-4 py-3"><TierBadge tier={c.tier} compact /></td>
                    <td className="px-4 py-3"><StatusBadge status={c.status} /></td>
                    <td className="px-4 py-3 text-[#64748B]">{c.assignedTechnicianName || 'Unassigned'}</td>
                    <td className="px-4 py-3 text-[#64748B]">{formatDate(c.submittedAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
