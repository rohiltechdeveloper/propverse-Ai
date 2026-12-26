import { useMemo, useState } from 'react';
import { ArrowRight, LayoutGrid, List, MapPin, RotateCcw } from 'lucide-react';
import { Link, useOutletContext } from 'react-router-dom';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { PendingInvitationsBanner } from '../../components/manager/properties/PendingInvitationsBanner';
import { PROPERTY_TYPES } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerPropertyService } from '../../services/managerPropertyService';

export function Properties() {
  const outletCtx = useOutletContext();
  const { data: properties, loading, error, refetch } = useAsyncData(
    () => managerPropertyService.getAssignedProperties(),
    []
  );
  const { data: invitations, refetch: refetchInvitations } = useAsyncData(
    () => managerPropertyService.getInvitations(),
    []
  );

  const [viewMode, setViewMode] = useState('grid');
  const [search, setSearch] = useState('');
  const [propertyType, setPropertyType] = useState('all');
  const [maintenanceStatus, setMaintenanceStatus] = useState('all');
  const [complaintFilter, setComplaintFilter] = useState('all');
  const [sortBy, setSortBy] = useState('name_asc');

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = (properties || []).filter((p) => {
      const okSearch =
        !q ||
        p.name.toLowerCase().includes(q) ||
        p.address.toLowerCase().includes(q) ||
        p.ownerName.toLowerCase().includes(q);
      const okType = propertyType === 'all' || p.propertyType === propertyType;
      const okMaint = maintenanceStatus === 'all' || p.maintenanceStatus === maintenanceStatus;
      const okCmp =
        complaintFilter === 'all' ||
        (complaintFilter === 'open' && p.openComplaintsCount > 0) ||
        (complaintFilter === 'critical' && p.criticalComplaintsCount > 0);
      return okSearch && okType && okMaint && okCmp;
    });

    return [...list].sort((a, b) => {
      if (sortBy === 'complaints_desc') return b.openComplaintsCount - a.openComplaintsCount;
      if (sortBy === 'health_asc') return a.healthScore - b.healthScore;
      return a.name.localeCompare(b.name);
    });
  }, [properties, search, propertyType, maintenanceStatus, complaintFilter, sortBy]);

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader title="My Assigned Properties" subtitle="Properties currently delegated to your management account." />
        <LoadingSkeleton variant="cards" count={4} />
      </div>
    );
  }

  if (error) {
    return <ErrorState title="Unable to load assigned properties" message={error} onRetry={refetch} />;
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="My Assigned Properties"
        subtitle={`Managing ${filtered.length} assigned properties across multiple property owners. Ownership transfer is owner-only.`}
        actions={
          <div className="inline-flex rounded-lg border border-[#E2E8F0] bg-white p-1">
            <button type="button" onClick={() => setViewMode('grid')} className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1.5 text-xs font-medium ${viewMode === 'grid' ? 'bg-[#2563EB] text-white' : 'text-[#64748B]'}`}>
              <LayoutGrid className="h-3.5 w-3.5" /> Grid
            </button>
            <button type="button" onClick={() => setViewMode('list')} className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1.5 text-xs font-medium ${viewMode === 'list' ? 'bg-[#2563EB] text-white' : 'text-[#64748B]'}`}>
              <List className="h-3.5 w-3.5" /> List
            </button>
          </div>
        }
      />

      <PendingInvitationsBanner
        invitations={invitations || []}
        onResponded={async () => {
          await Promise.all([refetchInvitations(), refetch()]);
          outletCtx?.refreshShellData?.();
        }}
      />

      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs sm:grid-cols-2 lg:grid-cols-5">
        <div className="sm:col-span-2 flex flex-col justify-end">
          <SearchInput value={search} onChange={setSearch} placeholder="Search property, address, or owner name..." />
        </div>
        <FilterDropdown label="Property Type" value={propertyType} onChange={setPropertyType} options={PROPERTY_TYPES.map((t) => ({ value: t, label: t }))} />
        <FilterDropdown label="Maintenance Status" value={maintenanceStatus} onChange={setMaintenanceStatus} options={[{ value: 'Healthy', label: 'Healthy' }, { value: 'Watchlist', label: 'Watchlist' }, { value: 'Attention Required', label: 'Attention Required' }]} />
        <div className="flex items-end gap-2">
          <FilterDropdown label="Complaints" value={complaintFilter} onChange={setComplaintFilter} options={[{ value: 'open', label: 'Has Open Complaints' }, { value: 'critical', label: 'Has Critical (T1)' }]} className="flex-1" />
          <select value={sortBy} onChange={(e) => setSortBy(e.target.value)} aria-label="Sort properties" className="h-9 rounded-lg border border-[#E2E8F0] bg-white px-2 text-xs">
            <option value="name_asc">A–Z</option>
            <option value="complaints_desc">Most Complaints</option>
            <option value="health_asc">Lowest Health</option>
          </select>
        </div>
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          title="No assigned properties match filters"
          action={<button type="button" onClick={() => { setSearch(''); setPropertyType('all'); setMaintenanceStatus('all'); setComplaintFilter('all'); }} className="inline-flex items-center gap-1 rounded-lg border border-[#E2E8F0] px-3 py-1.5 text-xs font-medium"><RotateCcw className="h-3.5 w-3.5" /> Reset</button>}
        />
      ) : viewMode === 'grid' ? (
        <div className="grid grid-cols-1 gap-5 md:grid-cols-2 xl:grid-cols-3">
          {filtered.map((p) => (
            <article key={p.id} className="overflow-hidden rounded-xl border border-[#E2E8F0] bg-white shadow-xs flex flex-col">
              <div className="relative h-36 border-b border-[#E2E8F0]">
                <img src={p.imageUrl} alt={p.name} className="h-full w-full object-cover" />
                {p.criticalComplaintsCount > 0 && (
                  <span className="absolute right-3 top-3 rounded bg-[#FEF2F2] border border-red-200 px-2 py-0.5 text-[11px] font-semibold text-[#DC2626]">
                    {p.criticalComplaintsCount} Critical
                  </span>
                )}
              </div>
              <div className="p-5 flex-1 flex flex-col justify-between gap-3">
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-[11px] font-semibold uppercase text-[#2563EB]">{p.propertyType}</p>
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-[#64748B]">ID #{p.id}</span>
                  </div>
                  <h3 className="mt-0.5 text-base font-semibold text-[#0F172A]">{p.name}</h3>
                  <p className="mt-1 flex items-center gap-1 text-xs text-[#64748B]"><MapPin className="h-3.5 w-3.5 shrink-0" />{p.address}</p>
                  <p className="mt-1 text-xs text-[#64748B]">Owner: <strong className="text-[#0F172A]">{p.ownerName}</strong></p>
                </div>
                <div className="grid grid-cols-4 gap-1.5 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-2.5 text-center text-[11px]">
                  <div><p className="text-[#64748B]">Floors</p><p className="font-semibold text-[#0F172A]">{p.floors}</p></div>
                  <div><p className="text-[#64748B]">Units</p><p className="font-semibold text-[#0F172A]">{p.totalUnits}</p></div>
                  <div><p className="text-[#64748B]">Occ/Vac</p><p className="font-semibold text-[#0F172A]">{p.occupiedUnits}/{p.vacantUnits}</p></div>
                  <div><p className="text-[#64748B]">Open</p><p className="font-semibold text-[#DC2626]">{p.openComplaintsCount}</p></div>
                </div>
                <div className="flex items-center justify-between">
                  <StatusBadge status={p.maintenanceStatus === 'Healthy' ? 'Good' : p.maintenanceStatus === 'Watchlist' ? 'Fair' : 'Attention Required'} labelOverride={`${p.maintenanceStatus} · ${p.healthScore}%`} />
                  <Link to={`/manager/properties/${p.id}`} className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:underline">
                    View Details <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                </div>
              </div>
            </article>
          ))}
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map((p) => (
            <div key={p.id} className="flex flex-col gap-3 rounded-xl border border-[#E2E8F0] bg-white p-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-4 min-w-0">
                <img src={p.imageUrl} alt={p.name} className="h-16 w-24 rounded-lg border border-[#E2E8F0] object-cover shrink-0" />
                <div className="min-w-0">
                  <h3 className="truncate text-sm font-semibold text-[#0F172A]">
                    {p.name} <span className="ml-1.5 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-[#64748B]">ID #{p.id}</span>
                  </h3>
                  <p className="truncate text-xs text-[#64748B]">{p.address} · Owner: {p.ownerName}</p>
                  <p className="text-xs text-[#64748B]">{p.floors} floors · {p.occupiedUnits}/{p.totalUnits} occupied · {p.openComplaintsCount} open complaints · Health {p.healthScore}%</p>
                </div>
              </div>
              <Link to={`/manager/properties/${p.id}`} className="inline-flex items-center gap-1 rounded-lg bg-[#2563EB] px-3 py-2 text-xs font-semibold text-white">
                View Details <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
