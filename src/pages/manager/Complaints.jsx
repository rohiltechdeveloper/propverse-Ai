import { useMemo, useState } from 'react';
import { ExternalLink, RotateCcw } from 'lucide-react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { DataTable } from '../../components/common/DataTable';
import { DateRangeFilter } from '../../components/common/DateRangeFilter';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import {
  AI_ASSESSMENT_STATUSES,
  COMPLAINT_CATEGORIES,
  COMPLAINT_STATUSES,
  TIER_CONFIG,
} from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerComplaintService } from '../../services/managerComplaintService';
import { managerPropertyService } from '../../services/managerPropertyService';
import { formatDate } from '../../utils/formatters';

export function Complaints() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { data: complaints, loading, error, refetch } = useAsyncData(() => managerComplaintService.getComplaints(), []);
  const { data: properties } = useAsyncData(() => managerPropertyService.getAssignedProperties(), []);

  const [propertyId, setPropertyId] = useState('all');
  const [unitFilter, setUnitFilter] = useState('all');
  const [category, setCategory] = useState('all');
  const [status, setStatus] = useState('all');
  const [aiStatus, setAiStatus] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);

  const search = searchParams.get('search') || '';
  const tier = searchParams.get('tier') || 'all';

  const setParam = (key, val) => {
    const next = new URLSearchParams(searchParams);
    if (val && val !== 'all') next.set(key, val);
    else next.delete(key);
    setSearchParams(next, { replace: true });
    setPage(1);
  };

  const unitOptions = useMemo(() => {
    const set = new Set((complaints || []).filter((c) => propertyId === 'all' || c.propertyId === propertyId).map((c) => c.unitNumber));
    return [...set].map((u) => ({ value: u, label: u }));
  }, [complaints, propertyId]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (complaints || []).filter((c) => {
      const okSearch = !q || c.id.toLowerCase().includes(q) || c.title.toLowerCase().includes(q) || c.tenantName.toLowerCase().includes(q) || c.propertyName.toLowerCase().includes(q);
      const okProp = propertyId === 'all' || c.propertyId === propertyId;
      const okUnit = unitFilter === 'all' || c.unitNumber === unitFilter;
      const okCat = category === 'all' || c.category === category;
      const okTier = tier === 'all' || c.tier === tier;
      const okStatus = status === 'all' || c.status === status;
      const okAi = aiStatus === 'all' || c.aiAssessmentStatus === aiStatus;
      const day = c.submittedAt.slice(0, 10);
      const okFrom = !dateFrom || day >= dateFrom;
      const okTo = !dateTo || day <= dateTo;
      return okSearch && okProp && okUnit && okCat && okTier && okStatus && okAi && okFrom && okTo;
    });
  }, [complaints, search, propertyId, unitFilter, category, tier, status, aiStatus, dateFrom, dateTo]);

  const clearAll = () => {
    setPropertyId('all');
    setUnitFilter('all');
    setCategory('all');
    setStatus('all');
    setAiStatus('all');
    setDateFrom('');
    setDateTo('');
    setSearchParams({});
    setPage(1);
  };

  const columns = [
    { key: 'id', label: 'ID', render: (r) => <span className="font-semibold text-[#2563EB] whitespace-nowrap">{r.id}</span> },
    { key: 'title', label: 'Title', render: (r) => <p className="max-w-xs truncate font-medium text-[#0F172A]">{r.title}</p> },
    { key: 'propertyName', label: 'Property', cellClassName: 'whitespace-nowrap' },
    { key: 'unitNumber', label: 'Unit', cellClassName: 'whitespace-nowrap text-[#64748B]' },
    { key: 'tenantName', label: 'Tenant', cellClassName: 'whitespace-nowrap' },
    { key: 'category', label: 'Category', cellClassName: 'whitespace-nowrap text-[#64748B]' },
    { key: 'tier', label: 'AI Tier', render: (r) => <TierBadge tier={r.tier} compact /> },
    { key: 'aiAssessmentStatus', label: 'AI Status', render: (r) => <StatusBadge status={r.aiAssessmentStatus === 'completed' ? 'Active' : r.aiAssessmentStatus === 'pending' ? 'pending' : 'submitted'} labelOverride={AI_ASSESSMENT_STATUSES[r.aiAssessmentStatus]?.label || r.aiAssessmentStatus} /> },
    { key: 'status', label: 'Status', render: (r) => <StatusBadge status={r.status} /> },
    { key: 'submittedAt', label: 'Submitted', render: (r) => <span className="whitespace-nowrap text-[#64748B]">{formatDate(r.submittedAt)}</span> },
    { key: 'assignedTechnicianName', label: 'Technician', render: (r) => r.assignedTechnicianName || <span className="text-[#94A3B8]">Unassigned</span> },
    {
      key: 'actions',
      label: 'Actions',
      render: (r) => (
        <Link to={`/manager/complaints/${r.id}`} onClick={(e) => e.stopPropagation()} className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] px-2 py-1 text-xs font-medium text-[#2563EB] hover:bg-blue-50">
          Process <ExternalLink className="h-3 w-3" />
        </Link>
      ),
    },
  ];

  if (loading) return <LoadingSkeleton variant="table" count={7} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader title="Complaints Operations Inbox" subtitle="Daily complaint review, AI assessment inspection, technician dispatch, and escalation queue across assigned properties." />

      <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div className="sm:col-span-2 flex flex-col justify-end">
            <SearchInput value={search} onChange={(v) => setParam('search', v)} placeholder="Search complaint ID, title, tenant, property..." />
          </div>
          <FilterDropdown label="Property" value={propertyId} onChange={(v) => { setPropertyId(v); setUnitFilter('all'); setPage(1); }} options={(properties || []).map((p) => ({ value: p.id, label: p.name }))} />
          <FilterDropdown label="Unit" value={unitFilter} onChange={(v) => { setUnitFilter(v); setPage(1); }} options={unitOptions} />
          <FilterDropdown label="Tier" value={tier} onChange={(v) => setParam('tier', v)} options={Object.values(TIER_CONFIG).map((t) => ({ value: t.key, label: t.label }))} />
        </div>
        <div className="flex flex-wrap items-end justify-between gap-3 border-t border-[#E2E8F0] pt-3">
          <div className="flex flex-wrap items-end gap-3">
            <FilterDropdown label="Category" value={category} onChange={(v) => { setCategory(v); setPage(1); }} options={COMPLAINT_CATEGORIES.map((c) => ({ value: c, label: c }))} className="w-44" />
            <FilterDropdown label="Status" value={status} onChange={(v) => { setStatus(v); setPage(1); }} options={Object.values(COMPLAINT_STATUSES).map((s) => ({ value: s.key, label: s.label }))} className="w-44" />
            <FilterDropdown label="AI Status" value={aiStatus} onChange={(v) => { setAiStatus(v); setPage(1); }} options={Object.values(AI_ASSESSMENT_STATUSES).map((a) => ({ value: a.key, label: a.label }))} className="w-36" />
            <DateRangeFilter dateFrom={dateFrom} dateTo={dateTo} onDateFromChange={setDateFrom} onDateToChange={setDateTo} />
          </div>
          <button type="button" onClick={clearAll} className="inline-flex h-9 items-center gap-1 rounded-lg border border-[#E2E8F0] px-3 text-xs font-medium hover:bg-slate-50">
            <RotateCcw className="h-3.5 w-3.5" /> Clear Filters
          </button>
        </div>
      </div>

      <DataTable columns={columns} rows={filtered} onRowClick={(r) => navigate(`/manager/complaints/${r.id}`)} page={page} pageSize={8} onPageChange={setPage} />
    </div>
  );
}
