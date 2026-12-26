import { useMemo, useState } from 'react';
import { Eye, ExternalLink, RotateCcw } from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import { DataTable } from '../../components/common/DataTable';
import { DateRangeFilter } from '../../components/common/DateRangeFilter';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { ComplaintDetailDrawer } from '../../components/complaints/ComplaintDetailDrawer';
import {
  COMPLAINT_CATEGORIES,
  COMPLAINT_STATUSES,
  TIER_CONFIG,
} from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { complaintService } from '../../services/complaintService';
import { propertyService } from '../../services/propertyService';
import { formatDate } from '../../utils/formatters';

export function ComplaintsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [propertyId, setPropertyId] = useState('all');
  const [status, setStatus] = useState('all');
  const [category, setCategory] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [sortKey, setSortKey] = useState('submittedAt');
  const [sortDirection, setSortDirection] = useState('desc');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(8);
  const [drawerComplaintId, setDrawerComplaintId] = useState(null);

  const search = searchParams.get('search') || '';
  const tier = searchParams.get('tier') || 'all';

  const setSearch = (val) => {
    const next = new URLSearchParams(searchParams);
    if (val) {
      next.set('search', val);
    } else {
      next.delete('search');
    }
    setSearchParams(next, { replace: true });
  };

  const setTier = (val) => {
    const next = new URLSearchParams(searchParams);
    if (val && val !== 'all') {
      next.set('tier', val);
    } else {
      next.delete('tier');
    }
    setSearchParams(next, { replace: true });
  };

  const { data: complaints, loading, error, refetch } = useAsyncData(
    () => complaintService.getComplaints(),
    []
  );
  const { data: properties } = useAsyncData(
    () => propertyService.getProperties(),
    []
  );

  const filteredAndSorted = useMemo(() => {
    if (!complaints) return [];
    const q = search.trim().toLowerCase();

    const filtered = complaints.filter((c) => {
      const matchesSearch =
        !q ||
        c.id.toLowerCase().includes(q) ||
        c.title.toLowerCase().includes(q) ||
        c.propertyName.toLowerCase().includes(q) ||
        c.unitNumber.toLowerCase().includes(q) ||
        c.tenantName.toLowerCase().includes(q) ||
        (c.assignedTechnicianName || '').toLowerCase().includes(q);
      const matchesProp = propertyId === 'all' || c.propertyId === propertyId;
      const matchesTier = tier === 'all' || c.tier === tier;
      const matchesStatus = status === 'all' || c.status === status;
      const matchesCategory = category === 'all' || c.category === category;
      const submittedDay = c.submittedAt.slice(0, 10);
      const matchesFrom = !dateFrom || submittedDay >= dateFrom;
      const matchesTo = !dateTo || submittedDay <= dateTo;

      return (
        matchesSearch &&
        matchesProp &&
        matchesTier &&
        matchesStatus &&
        matchesCategory &&
        matchesFrom &&
        matchesTo
      );
    });

    const tierRank = { tier_1: 1, tier_2: 2, tier_3: 3 };
    return [...filtered].sort((a, b) => {
      let cmp;
      if (sortKey === 'submittedAt') {
        cmp = new Date(a.submittedAt) - new Date(b.submittedAt);
      } else if (sortKey === 'tier') {
        cmp = (tierRank[a.tier] || 9) - (tierRank[b.tier] || 9);
      } else {
        cmp = String(a[sortKey] || '').localeCompare(String(b[sortKey] || ''));
      }
      return sortDirection === 'asc' ? cmp : -cmp;
    });
  }, [
    complaints,
    search,
    propertyId,
    tier,
    status,
    category,
    dateFrom,
    dateTo,
    sortKey,
    sortDirection,
  ]);

  const handleSort = (key) => {
    if (sortKey === key) {
      setSortDirection((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortKey(key);
      setSortDirection('asc');
    }
    setPage(1);
  };

  const clearFilters = () => {
    setPropertyId('all');
    setStatus('all');
    setCategory('all');
    setDateFrom('');
    setDateTo('');
    setPage(1);
    setSearchParams({});
  };

  const columns = [
    {
      key: 'id',
      label: 'Complaint ID',
      sortable: true,
      render: (row) => (
        <span className="font-semibold text-[#2563EB] whitespace-nowrap">{row.id}</span>
      ),
    },
    {
      key: 'title',
      label: 'Complaint Title',
      sortable: true,
      render: (row) => (
        <div className="max-w-xs">
          <p className="truncate font-medium text-[#0F172A]">{row.title}</p>
        </div>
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
    { key: 'unitNumber', label: 'Unit', cellClassName: 'whitespace-nowrap text-[#64748B]' },
    { key: 'tenantName', label: 'Tenant', cellClassName: 'whitespace-nowrap' },
    { key: 'category', label: 'Category', sortable: true, cellClassName: 'whitespace-nowrap text-[#64748B]' },
    {
      key: 'tier',
      label: 'AI Tier',
      sortable: true,
      render: (row) => <TierBadge tier={row.tier} compact />,
    },
    {
      key: 'status',
      label: 'Status',
      sortable: true,
      render: (row) => <StatusBadge status={row.status} />,
    },
    {
      key: 'submittedAt',
      label: 'Submitted',
      sortable: true,
      render: (row) => <span className="whitespace-nowrap text-[#64748B]">{formatDate(row.submittedAt)}</span>,
    },
    {
      key: 'assignedTechnicianName',
      label: 'Technician',
      render: (row) => (
        <span className="whitespace-nowrap text-[#0F172A]">
          {row.assignedTechnicianName || <span className="text-[#94A3B8]">Unassigned</span>}
        </span>
      ),
    },
    {
      key: 'actions',
      label: 'Actions',
      render: (row) => (
        <div className="flex items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
          <button
            type="button"
            onClick={() => setDrawerComplaintId(row.id)}
            title="Quick inspect"
            className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-2 py-1 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
          >
            <Eye className="h-3.5 w-3.5 text-[#64748B]" />
            Inspect
          </button>
          <Link
            to={`/owner/complaints/${row.id}`}
            title="Open full complaint page"
            className="inline-flex items-center justify-center rounded-md border border-[#E2E8F0] bg-white p-1.5 text-[#2563EB] hover:bg-blue-50"
          >
            <ExternalLink className="h-3.5 w-3.5" />
          </Link>
        </div>
      ),
    },
  ];

  const hasActiveFilters =
    search ||
    propertyId !== 'all' ||
    tier !== 'all' ||
    status !== 'all' ||
    category !== 'all' ||
    dateFrom ||
    dateTo;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Maintenance & Complaint Monitoring"
        subtitle="Owner read-only oversight of complaint details, AI assessments, critical incidents, technician assignments, and verification status. Daily complaint processing is handled by your Property Manager."
        badge={
          <span className="rounded-md border border-slate-200 bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-[#64748B]">
            Owner Monitoring View
          </span>
        }
      />

      {/* Quick Tier Summary Bar */}
      {complaints && (
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => {
              setTier('all');
              setPage(1);
            }}
            className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
              tier === 'all'
                ? 'border-[#2563EB] bg-blue-50 text-[#2563EB]'
                : 'border-[#E2E8F0] bg-white text-[#64748B] hover:text-[#0F172A]'
            }`}
          >
            All ({complaints.length})
          </button>
          {Object.values(TIER_CONFIG).map((t) => {
            const count = complaints.filter((c) => c.tier === t.key).length;
            const active = tier === t.key;
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => {
                  setTier(t.key);
                  setPage(1);
                }}
                className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? `${t.bgClass} ${t.textClass} ${t.borderClass}`
                    : 'border-[#E2E8F0] bg-white text-[#64748B] hover:text-[#0F172A]'
                }`}
              >
                <span className={`h-2 w-2 rounded-full ${t.dotClass}`} />
                {t.label} ({count})
              </button>
            );
          })}
        </div>
      )}

      {/* Multi-Facet Filter Bar */}
      <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs space-y-3">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <div className="sm:col-span-2 flex flex-col justify-end">
            <SearchInput
              value={search}
              onChange={(val) => {
                setSearch(val);
                setPage(1);
              }}
              placeholder="Search ID, title, unit, tenant, or technician..."
              ariaLabel="Search complaints"
            />
          </div>

          <FilterDropdown
            label="Property"
            value={propertyId}
            onChange={(val) => {
              setPropertyId(val);
              setPage(1);
            }}
            options={(properties || []).map((p) => ({ value: p.id, label: p.name }))}
          />

          <FilterDropdown
            label="AI Tier"
            value={tier}
            onChange={(val) => {
              setTier(val);
              setPage(1);
            }}
            options={Object.values(TIER_CONFIG).map((t) => ({
              value: t.key,
              label: t.label,
            }))}
          />

          <FilterDropdown
            label="Status"
            value={status}
            onChange={(val) => {
              setStatus(val);
              setPage(1);
            }}
            options={Object.values(COMPLAINT_STATUSES).map((s) => ({
              value: s.key,
              label: s.label,
            }))}
          />
        </div>

        <div className="flex flex-col gap-3 border-t border-[#E2E8F0] pt-3 lg:flex-row lg:items-end lg:justify-between">
          <div className="flex flex-wrap items-end gap-3">
            <FilterDropdown
              label="Category"
              value={category}
              onChange={(val) => {
                setCategory(val);
                setPage(1);
              }}
              options={COMPLAINT_CATEGORIES.map((c) => ({ value: c, label: c }))}
              className="w-48"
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

          {hasActiveFilters && (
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
        <LoadingSkeleton variant="table" count={7} />
      ) : error ? (
        <ErrorState title="Unable to load complaints" message={error} onRetry={refetch} />
      ) : (
        <DataTable
          columns={columns}
          rows={filteredAndSorted}
          sortKey={sortKey}
          sortDirection={sortDirection}
          onSort={handleSort}
          onRowClick={(row) => setDrawerComplaintId(row.id)}
          page={page}
          pageSize={pageSize}
          onPageChange={setPage}
          onPageSizeChange={(size) => {
            setPageSize(size);
            setPage(1);
          }}
          emptyAction={
            hasActiveFilters ? (
              <button
                type="button"
                onClick={clearFilters}
                className="rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
              >
                Clear All Filters
              </button>
            ) : null
          }
        />
      )}

      <ComplaintDetailDrawer
        complaintId={drawerComplaintId}
        onClose={() => setDrawerComplaintId(null)}
        onUpdated={refetch}
      />
    </div>
  );
}
