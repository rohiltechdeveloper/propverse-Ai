import { useMemo, useState } from 'react';
import { CheckCircle2, Clock, Download, HeartPulse, MessageSquareWarning, Printer } from 'lucide-react';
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
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { PropertySelector } from '../../components/common/PropertySelector';
import { StatCard } from '../../components/common/StatCard';
import { COMPLAINT_CATEGORIES, REPAIR_STATUSES, TIER_CONFIG } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerService } from '../../services/managerService';
import { exportToCsv, formatDate } from '../../utils/formatters';

export function Reports() {
  const [propertyId, setPropertyId] = useState('all');
  const [tier, setTier] = useState('all');
  const [category, setCategory] = useState('all');
  const [repairStatus, setRepairStatus] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');

  const { data, loading, error, refetch } = useAsyncData(
    () => managerService.getReports({ propertyId, tier, category, repairStatus, dateFrom, dateTo }),
    [propertyId, tier, category, repairStatus, dateFrom, dateTo]
  );

  const computed = useMemo(() => {
    if (!data) return null;
    const completed = data.repairs.filter((r) => ['completed', 'awaiting_verification', 'verified'].includes(r.status)).length;
    const completionRate = data.repairs.length ? Math.round((completed / data.repairs.length) * 100) : 0;
    const avgHealth = data.properties.length
      ? Math.round(data.properties.reduce((s, p) => s + p.healthScore, 0) / data.properties.length)
      : 0;
    const avgRes = data.monthlyTrends.length
      ? Math.round(data.monthlyTrends.reduce((s, m) => s + m.avgResolutionHours, 0) / data.monthlyTrends.length)
      : 0;

    const byProperty = data.properties.map((p) => {
      const pc = data.complaints.filter((c) => c.propertyId === p.id);
      return {
        name: p.name.length > 16 ? `${p.name.slice(0, 15)}…` : p.name,
        health: p.healthScore,
        tier_1: pc.filter((c) => c.tier === 'tier_1').length,
        tier_2: pc.filter((c) => c.tier === 'tier_2').length,
        tier_3: pc.filter((c) => c.tier === 'tier_3').length,
      };
    });

    const totalPrev = data.monthlyTrends.reduce((s, m) => s + m.preventive, 0);
    const totalReact = data.monthlyTrends.reduce((s, m) => s + m.reactive, 0);

    return {
      completionRate,
      avgHealth,
      avgRes,
      byProperty,
      mix: [
        { name: 'Preventive', value: totalPrev, color: '#16A34A' },
        { name: 'Reactive', value: totalReact, color: '#2563EB' },
      ],
    };
  }, [data]);

  const handleExport = () => {
    if (!data?.complaints?.length) {
      toast.info('No filtered records to export.');
      return;
    }
    exportToCsv(
      `propverse-manager-report-${new Date().toISOString().slice(0, 10)}.csv`,
      [
        { key: 'id', label: 'Complaint ID' },
        { key: 'propertyName', label: 'Property' },
        { key: 'unitNumber', label: 'Unit' },
        { key: 'category', label: 'Category' },
        { key: 'tier', label: 'Tier' },
        { key: 'status', label: 'Status' },
        { key: 'assignedTechnicianName', label: 'Technician' },
        { key: 'submittedAt', label: 'Submitted', accessor: (r) => formatDate(r.submittedAt) },
      ],
      data.complaints
    );
    toast.success(`Exported ${data.complaints.length} records to CSV`);
  };

  if (loading) return <LoadingSkeleton variant="cards" count={4} />;
  if (error || !data || !computed) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Operational Reports & Analytics"
        subtitle="Maintenance health, complaint volume, repair completion, technician metrics, and manager activity. No rental or accounting reports."
        actions={
          <>
            <button type="button" onClick={() => window.print()} className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-semibold hover:bg-slate-50">
              <Printer className="h-4 w-4" /> Print Report
            </button>
            <button type="button" onClick={handleExport} className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8]">
              <Download className="h-4 w-4" /> Export CSV
            </button>
          </>
        }
      />

      <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <PropertySelector properties={data.properties} value={propertyId} onChange={setPropertyId} />
          <FilterDropdown label="Complaint Tier" value={tier} onChange={setTier} options={Object.values(TIER_CONFIG).map((t) => ({ value: t.key, label: t.label }))} />
          <FilterDropdown label="Category" value={category} onChange={setCategory} options={COMPLAINT_CATEGORIES.map((c) => ({ value: c, label: c }))} />
          <FilterDropdown label="Repair Status" value={repairStatus} onChange={setRepairStatus} options={Object.values(REPAIR_STATUSES).map((s) => ({ value: s.key, label: s.label }))} />
        </div>
        <DateRangeFilter dateFrom={dateFrom} dateTo={dateTo} onDateFromChange={setDateFrom} onDateToChange={setDateTo} />
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard title="Avg Property Health" value={`${computed.avgHealth}%`} icon={HeartPulse} accent="green" />
        <StatCard title="Filtered Complaints" value={data.complaints.length} icon={MessageSquareWarning} accent="blue" />
        <StatCard title="Repair Completion" value={`${computed.completionRate}%`} icon={CheckCircle2} accent="green" />
        <StatCard title="Avg Resolution Time" value={`${computed.avgRes} hrs`} icon={Clock} accent="blue" />
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <ChartCard title="Complaints by Property & Tier">
          <div className="h-60 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={computed.byProperty} margin={{ top: 6, right: 8, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                <XAxis dataKey="name" tick={{ fontSize: 10, fill: '#64748B' }} />
                <YAxis allowDecimals={false} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: '11px' }} />
                <Bar dataKey="tier_1" stackId="a" name="Critical" fill="#DC2626" />
                <Bar dataKey="tier_2" stackId="a" name="Urgent" fill="#F59E0B" />
                <Bar dataKey="tier_3" stackId="a" name="Routine" fill="#16A34A" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard title="Monthly Complaint Trends">
          <div className="h-60 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data.monthlyTrends} margin={{ top: 6, right: 8, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                <XAxis dataKey="month" />
                <YAxis allowDecimals={false} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: '11px' }} />
                <Line type="monotone" dataKey="critical" name="Critical" stroke="#DC2626" strokeWidth={2} />
                <Line type="monotone" dataKey="urgent" name="Urgent" stroke="#F59E0B" strokeWidth={2} />
                <Line type="monotone" dataKey="routine" name="Routine" stroke="#16A34A" strokeWidth={2} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard title="Preventive vs Reactive Maintenance">
          <div className="h-56 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={computed.mix} dataKey="value" nameKey="name" innerRadius={48} outerRadius={76} paddingAngle={4}>
                  {computed.mix.map((m) => <Cell key={m.name} fill={m.color} />)}
                </Pie>
                <Tooltip />
                <Legend />
              </PieChart>
            </ResponsiveContainer>
          </div>
        </ChartCard>

        <ChartCard title="Manager Operational Activity Summary">
          <div className="grid grid-cols-2 gap-3 text-xs pt-2">
            <div className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-4"><p className="text-[#64748B]">Complaints Reviewed</p><p className="mt-1 text-2xl font-semibold text-[#0F172A]">{data.managerActivity.complaintsReviewed}</p></div>
            <div className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-4"><p className="text-[#64748B]">Repairs Dispatched</p><p className="mt-1 text-2xl font-semibold text-[#0F172A]">{data.managerActivity.repairsDispatched}</p></div>
            <div className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-4"><p className="text-[#64748B]">Approvals Requested</p><p className="mt-1 text-2xl font-semibold text-[#0F172A]">{data.managerActivity.approvalsSubmitted}</p></div>
            <div className="rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-4"><p className="text-[#64748B]">Verifications Closed</p><p className="mt-1 text-2xl font-semibold text-[#0F172A]">{data.managerActivity.verificationsCompleted}</p></div>
          </div>
        </ChartCard>
      </div>

      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3">
        <h2 className="text-base font-semibold text-[#0F172A]">Technician Performance</h2>
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-[#E2E8F0] text-left text-xs">
            <thead className="bg-[#F8FAFC] text-[11px] font-semibold uppercase text-[#64748B]">
              <tr><th className="px-4 py-3">Technician</th><th className="px-4 py-3">Specialty</th><th className="px-4 py-3">Completed Jobs</th><th className="px-4 py-3">Avg Resolution</th></tr>
            </thead>
            <tbody className="divide-y divide-[#E2E8F0]">
              {data.technicianPerformance.map((t) => (
                <tr key={t.id}><td className="px-4 py-3 font-semibold">{t.name}</td><td className="px-4 py-3 text-[#64748B]">{t.specialty}</td><td className="px-4 py-3">{t.completedJobs}</td><td className="px-4 py-3 text-[#64748B]">{t.avgResolutionHours} hrs</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
