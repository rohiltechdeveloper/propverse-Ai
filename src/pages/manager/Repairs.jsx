import { useMemo, useState } from 'react';
import { ExternalLink, RotateCcw } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { DataTable } from '../../components/common/DataTable';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { REPAIR_STATUSES } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerPropertyService } from '../../services/managerPropertyService';
import { managerRepairService } from '../../services/managerRepairService';
import { formatDate } from '../../utils/formatters';

export function Repairs() {
  const navigate = useNavigate();
  const { data: repairs, loading, error, refetch } = useAsyncData(() => managerRepairService.getRepairs(), []);
  const { data: properties } = useAsyncData(() => managerPropertyService.getAssignedProperties(), []);

  const [search, setSearch] = useState('');
  const [propertyId, setPropertyId] = useState('all');
  const [status, setStatus] = useState('all');
  const [page, setPage] = useState(1);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (repairs || []).filter((r) => {
      const okQ = !q || r.id.toLowerCase().includes(q) || r.complaintId.toLowerCase().includes(q) || r.description.toLowerCase().includes(q) || (r.technicianName || '').toLowerCase().includes(q);
      const okProp = propertyId === 'all' || r.propertyId === propertyId;
      const okStatus = status === 'all' || r.status === status;
      return okQ && okProp && okStatus;
    });
  }, [repairs, search, propertyId, status]);

  const columns = [
    { key: 'id', label: 'Job ID', render: (r) => <span className="font-semibold text-[#2563EB] whitespace-nowrap">{r.id}</span> },
    { key: 'complaintId', label: 'Complaint', render: (r) => <Link to={`/manager/complaints/${r.complaintId}`} onClick={(e) => e.stopPropagation()} className="hover:text-[#2563EB] whitespace-nowrap">{r.complaintId}</Link> },
    { key: 'propertyName', label: 'Property', cellClassName: 'whitespace-nowrap' },
    { key: 'unitNumber', label: 'Unit', cellClassName: 'whitespace-nowrap text-[#64748B]' },
    { key: 'description', label: 'Repair Description', render: (r) => <p className="max-w-xs truncate">{r.description}</p> },
    { key: 'technicianName', label: 'Technician', render: (r) => r.technicianName || <span className="text-[#94A3B8]">Unassigned</span> },
    { key: 'priority', label: 'Priority', render: (r) => <TierBadge tier={r.priority} compact /> },
    { key: 'status', label: 'Status', render: (r) => <StatusBadge status={r.status} /> },
    { key: 'startDate', label: 'Start Date', render: (r) => <span className="whitespace-nowrap text-[#64748B]">{formatDate(r.startDate)}</span> },
    { key: 'expectedCompletionDate', label: 'Expected', render: (r) => <span className="whitespace-nowrap text-[#64748B]">{formatDate(r.expectedCompletionDate)}</span> },
    { key: 'actions', label: 'Actions', render: (r) => <Link to={`/manager/repairs/${r.id}`} onClick={(e) => e.stopPropagation()} className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] px-2 py-1 text-xs font-medium text-[#2563EB]">Track <ExternalLink className="h-3 w-3" /></Link> },
  ];

  if (loading) return <LoadingSkeleton variant="table" count={7} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader title="Repair Tracking" subtitle="Coordinate technician dispatch, track repair progress, inspect evidence, and process verifications." />

      <div className="flex flex-wrap gap-1.5">
        <button type="button" onClick={() => setStatus('all')} className={`rounded-lg border px-2.5 py-1 text-xs font-semibold ${status === 'all' ? 'border-[#2563EB] bg-[#2563EB] text-white' : 'border-[#E2E8F0] bg-white text-[#64748B]'}`}>All</button>
        {Object.values(REPAIR_STATUSES).map((s) => (
          <button key={s.key} type="button" onClick={() => { setStatus(s.key); setPage(1); }} className={`rounded-lg border px-2.5 py-1 text-xs font-semibold ${status === s.key ? 'border-[#2563EB] bg-blue-50 text-[#2563EB]' : 'border-[#E2E8F0] bg-white text-[#64748B]'}`}>
            {s.label}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs sm:grid-cols-4">
        <div className="sm:col-span-2 flex flex-col justify-end">
          <SearchInput value={search} onChange={(v) => { setSearch(v); setPage(1); }} placeholder="Search repair ID, complaint, description, technician..." />
        </div>
        <FilterDropdown label="Property" value={propertyId} onChange={(v) => { setPropertyId(v); setPage(1); }} options={(properties || []).map((p) => ({ value: p.id, label: p.name }))} />
        <div className="flex items-end">
          <button type="button" onClick={() => { setSearch(''); setPropertyId('all'); setStatus('all'); }} className="inline-flex h-9 items-center gap-1 rounded-lg border border-[#E2E8F0] px-3 text-xs font-medium hover:bg-slate-50">
            <RotateCcw className="h-3.5 w-3.5" /> Reset
          </button>
        </div>
      </div>

      <DataTable columns={columns} rows={filtered} onRowClick={(r) => navigate(`/manager/repairs/${r.id}`)} page={page} pageSize={8} onPageChange={setPage} />
    </div>
  );
}
