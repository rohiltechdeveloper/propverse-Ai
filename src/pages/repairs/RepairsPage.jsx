import { useMemo, useState } from 'react';
import { ExternalLink, RotateCcw, Wrench } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { DataTable } from '../../components/common/DataTable';
import { DateRangeFilter } from '../../components/common/DateRangeFilter';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { StatCard } from '../../components/common/StatCard';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { REPAIR_STATUSES, TIER_CONFIG } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { propertyService } from '../../services/propertyService';
import { repairService } from '../../services/repairService';
import { formatCurrency, formatDate } from '../../utils/formatters';

export function RepairsPage() {
  const navigate = useNavigate();
  const { data, loading, error, refetch } = useAsyncData(
    () => repairService.getRepairs(),
    []
  );
  const { data: properties } = useAsyncData(
    () => propertyService.getProperties(),
    []
  );

  const [search, setSearch] = useState('');
  const [propertyId, setPropertyId] = useState('all');
  const [priority, setPriority] = useState('all');
  const [status, setStatus] = useState('all');
  const [technicianId, setTechnicianId] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [sortKey, setSortKey] = useState('startDate');
  const [sortDirection, setSortDirection] = useState('desc');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(8);

  const repairs = useMemo(() => data?.repairs || [], [data]);
  const technicians = useMemo(() => data?.technicians || [], [data]);

  const filteredRepairs = useMemo(() => {
    const q = search.trim().toLowerCase();
    const filtered = repairs.filter((r) => {
      const okSearch =
        !q ||
        r.id.toLowerCase().includes(q) ||
        r.complaintId.toLowerCase().includes(q) ||
        r.title.toLowerCase().includes(q) ||
        r.propertyName.toLowerCase().includes(q) ||
        (r.technicianName || '').toLowerCase().includes(q);
      const okProp = propertyId === 'all' || r.propertyId === propertyId;
      const okPriority = priority === 'all' || r.priority === priority;
      const okStatus = status === 'all' || r.status === status;
      const okTech = technicianId === 'all' || r.technicianId === technicianId;
      const okFrom = !dateFrom || r.startDate >= dateFrom;
      const okTo = !dateTo || r.startDate <= dateTo;
      return okSearch && okProp && okPriority && okStatus && okTech && okFrom && okTo;
    });

    const tierRank = { tier_1: 1, tier_2: 2, tier_3: 3 };
    return [...filtered].sort((a, b) => {
      let cmp;
      if (sortKey === 'startDate') {
        cmp = new Date(a.startDate) - new Date(b.startDate);
      } else if (sortKey === 'estimatedCost') {
        cmp = (a.estimatedCost || 0) - (b.estimatedCost || 0);
      } else if (sortKey === 'priority') {
        cmp = (tierRank[a.priority] || 9) - (tierRank[b.priority] || 9);
      } else {
        cmp = String(a[sortKey] || '').localeCompare(String(b[sortKey] || ''));
      }
      return sortDirection === 'asc' ? cmp : -cmp;
    });
  }, [repairs, search, propertyId, priority, status, technicianId, dateFrom, dateTo, sortKey, sortDirection]);

  const stats = useMemo(() => {
    return {
      total: repairs.length,
      inProgress: repairs.filter((r) => ['assigned', 'accepted', 'in_progress'].includes(r.status)).length,
      waitingApproval: repairs.filter((r) => r.status === 'waiting_for_approval').length,
      awaitingVerification: repairs.filter((r) => ['completed', 'awaiting_verification'].includes(r.status)).length,
    };
  }, [repairs]);

  const clearFilters = () => {
    setSearch('');
    setPropertyId('all');
    setPriority('all');
    setStatus('all');
    setTechnicianId('all');
    setDateFrom('');
    setDateTo('');
    setPage(1);
  };

  const handleSort = (key) => {
    if (sortKey === key) {
      setSortDirection((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortKey(key);
      setSortDirection('asc');
    }
    setPage(1);
  };

  const columns = [
    {
      key: 'id',
      label: 'Job ID',
      sortable: true,
      render: (row) => <span className="font-semibold text-[#2563EB] whitespace-nowrap">{row.id}</span>,
    },
    {
      key: 'complaintId',
      label: 'Complaint ID',
      sortable: true,
      render: (row) => (
        <Link
          to={`/owner/complaints/${row.complaintId}`}
          onClick={(e) => e.stopPropagation()}
          className="font-medium text-[#0F172A] hover:text-[#2563EB] whitespace-nowrap"
        >
          {row.complaintId}
        </Link>
      ),
    },
    {
      key: 'propertyName',
      label: 'Property',
      sortable: true,
      render: (row) => (
        <div className="whitespace-nowrap">
          <p className="text-[#0F172A]">{row.propertyName}</p>
          <p className="text-[10px] font-medium text-[#64748B] tabular-nums">
            {row.propertyId ? `Property ID #${row.propertyId}` : 'Unlinked'}
          </p>
        </div>
      ),
    },
    {
      key: 'title',
      label: 'Repair Title',
      render: (row) => <p className="max-w-xs truncate font-medium text-[#0F172A]">{row.title}</p>,
    },
    {
      key: 'technicianName',
      label: 'Technician',
      render: (row) => (
        <span className="whitespace-nowrap">
          {row.technicianName || <span className="text-[#94A3B8]">Awaiting Assignment</span>}
        </span>
      ),
    },
    {
      key: 'priority',
      label: 'Priority',
      sortable: true,
      render: (row) => <TierBadge tier={row.priority} compact />,
    },
    {
      key: 'status',
      label: 'Repair Status',
      sortable: true,
      render: (row) => <StatusBadge status={row.status} />,
    },
    {
      key: 'estimatedCost',
      label: 'Est. Cost',
      sortable: true,
      render: (row) => (
        <span className="font-medium whitespace-nowrap tabular-nums">
          {formatCurrency(row.estimatedCost)}
        </span>
      ),
    },
    {
      key: 'startDate',
      label: 'Start Date',
      sortable: true,
      render: (row) => <span className="whitespace-nowrap text-[#64748B]">{formatDate(row.startDate)}</span>,
    },
    {
      key: 'actions',
      label: 'Actions',
      render: (row) => (
        <Link
          to={`/owner/repairs/${row.id}`}
          onClick={(e) => e.stopPropagation()}
          className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#2563EB] hover:bg-blue-50 whitespace-nowrap"
        >
          View Job <ExternalLink className="h-3 w-3" />
        </Link>
      ),
    },
  ];

  const hasFilters =
    search ||
    propertyId !== 'all' ||
    priority !== 'all' ||
    status !== 'all' ||
    technicianId !== 'all' ||
    dateFrom ||
    dateTo;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Repairs & Technicians"
        subtitle="Monitor technician assignments, job progress, repair costs, and completion verification."
      />

      {!loading && !error && (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatCard title="Total Tracked Jobs" value={stats.total} icon={Wrench} accent="blue" />
          <StatCard title="Active Field Work" value={stats.inProgress} subtitle="Assigned, accepted, or in progress" icon={Wrench} accent="blue" />
          <StatCard title="Waiting for Approval" value={stats.waitingApproval} subtitle="Owner cost review needed" icon={Wrench} accent="amber" />
          <StatCard title="Awaiting Verification" value={stats.awaitingVerification} subtitle="Technician work submitted" icon={Wrench} accent="green" />
        </div>
      )}

      <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div className="sm:col-span-2 flex flex-col justify-end">
            <SearchInput
              value={search}
              onChange={(v) => {
                setSearch(v);
                setPage(1);
              }}
              placeholder="Search Job ID, Complaint ID, title, or technician..."
              ariaLabel="Search repairs"
            />
          </div>
          <FilterDropdown
            label="Property"
            value={propertyId}
            onChange={(v) => {
              setPropertyId(v);
              setPage(1);
            }}
            options={(properties || []).map((p) => ({ value: p.id, label: p.name }))}
          />
          <FilterDropdown
            label="Priority"
            value={priority}
            onChange={(v) => {
              setPriority(v);
              setPage(1);
            }}
            options={Object.values(TIER_CONFIG).map((t) => ({ value: t.key, label: t.label }))}
          />
          <FilterDropdown
            label="Repair Status"
            value={status}
            onChange={(v) => {
              setStatus(v);
              setPage(1);
            }}
            options={Object.values(REPAIR_STATUSES).map((s) => ({ value: s.key, label: s.label }))}
          />
        </div>

        <div className="flex flex-col gap-3 border-t border-[#E2E8F0] pt-3 lg:flex-row lg:items-end lg:justify-between">
          <div className="flex flex-wrap items-end gap-3">
            <FilterDropdown
              label="Technician"
              value={technicianId}
              onChange={(v) => {
                setTechnicianId(v);
                setPage(1);
              }}
              options={technicians.map((t) => ({ value: t.id, label: t.name }))}
              className="w-56"
            />
            <DateRangeFilter
              dateFrom={dateFrom}
              dateTo={dateTo}
              onDateFromChange={(v) => {
                setDateFrom(v);
                setPage(1);
              }}
              onDateToChange={(v) => {
                setDateTo(v);
                setPage(1);
              }}
            />
          </div>

          {hasFilters && (
            <button
              type="button"
              onClick={clearFilters}
              className="inline-flex h-9 items-center gap-1.5 self-start rounded-lg border border-[#E2E8F0] bg-white px-3 text-xs font-medium text-[#0F172A] hover:bg-slate-50 lg:self-end"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Clear Filters
            </button>
          )}
        </div>
      </div>

      {loading ? (
        <LoadingSkeleton variant="table" count={6} />
      ) : error ? (
        <ErrorState title="Unable to load repair jobs" message={error} onRetry={refetch} />
      ) : (
        <DataTable
          columns={columns}
          rows={filteredRepairs}
          sortKey={sortKey}
          sortDirection={sortDirection}
          onSort={handleSort}
          onRowClick={(row) => navigate(`/owner/repairs/${row.id}`)}
          page={page}
          pageSize={pageSize}
          onPageChange={setPage}
          onPageSizeChange={(size) => {
            setPageSize(size);
            setPage(1);
          }}
        />
      )}
    </div>
  );
}
