import { useMemo, useState } from 'react';
import { Lock, UserPlus, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { DataTable } from '../../components/common/DataTable';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { CreateTenantModal } from '../../components/manager/tenants/CreateTenantModal';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerPropertyService } from '../../services/managerPropertyService';
import { formatDate } from '../../utils/formatters';

export function Tenants() {
  const { data: tenants, loading, error, refetch } = useAsyncData(() => managerPropertyService.getTenants(), []);
  const { data: properties } = useAsyncData(() => managerPropertyService.getAssignedProperties(), []);
  const { data: units, refetch: refetchUnits } = useAsyncData(() => managerPropertyService.getUnits(), []);

  const [search, setSearch] = useState('');
  const [propertyId, setPropertyId] = useState('all');
  const [unitFilter, setUnitFilter] = useState('all');
  const [selectedTenant, setSelectedTenant] = useState(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [page, setPage] = useState(1);

  const unitOptions = useMemo(() => {
    const relevant = (tenants || []).filter((t) => propertyId === 'all' || t.propertyId === propertyId);
    return relevant.map((t) => ({ value: t.unitNumber, label: `${t.unitNumber} (${t.propertyName})` }));
  }, [tenants, propertyId]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (tenants || []).filter((t) => {
      const okSearch = !q || t.name.toLowerCase().includes(q) || t.unitNumber.toLowerCase().includes(q) || t.propertyName.toLowerCase().includes(q);
      const okProp = propertyId === 'all' || t.propertyId === propertyId;
      const okUnit = unitFilter === 'all' || t.unitNumber === unitFilter;
      return okSearch && okProp && okUnit;
    });
  }, [tenants, search, propertyId, unitFilter]);

  const columns = [
    {
      key: 'name',
      label: 'Tenant',
      render: (r) => (
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-50 text-xs font-semibold text-[#2563EB]">{r.initials}</span>
          <span className="font-semibold text-[#0F172A]">{r.name}</span>
        </div>
      ),
    },
    { key: 'contactDisplay', label: 'Masked Contact', cellClassName: 'text-xs text-[#64748B]' },
    { key: 'propertyName', label: 'Assigned Property' },
    { key: 'unitNumber', label: 'Unit' },
    { key: 'occupancyStatus', label: 'Occupancy Status', render: (r) => <StatusBadge status="Active" labelOverride={r.occupancyStatus} /> },
    { key: 'activeComplaintsCount', label: 'Active Complaints', render: (r) => <span className={r.activeComplaintsCount > 0 ? 'font-semibold text-[#DC2626]' : 'text-[#64748B]'}>{r.activeComplaintsCount}</span> },
    { key: 'accountStatus', label: 'Account', render: (r) => <StatusBadge status={r.accountStatus} /> },
    { key: 'actions', label: 'Actions', render: (r) => <button type="button" onClick={(e) => { e.stopPropagation(); setSelectedTenant(r); }} className="rounded border border-[#E2E8F0] px-2.5 py-1 text-xs font-medium hover:bg-slate-50">Profile</button> },
  ];

  if (loading) return <LoadingSkeleton variant="table" count={6} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Tenants"
        subtitle="Residents occupying units in your assigned properties. Create tenant login accounts and assign them to vacant units."
        actions={
          <button
            type="button"
            disabled={!(properties || []).length}
            onClick={() => setCreateOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60"
          >
            <UserPlus className="h-4 w-4" /> Create Tenant
          </button>
        }
      />

      <div className="flex items-center gap-2 rounded-xl border border-blue-200 bg-blue-50/70 px-4 py-2.5 text-xs text-blue-900">
        <Lock className="h-4 w-4 shrink-0 text-[#2563EB]" />
        <span>Privacy-protected operational view only. Rental billing, payment tracking, and tenant KYC documents are excluded.</span>
      </div>

      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs sm:grid-cols-4">
        <div className="sm:col-span-2 flex flex-col justify-end">
          <SearchInput value={search} onChange={(v) => { setSearch(v); setPage(1); }} placeholder="Search tenant name, property, or unit..." />
        </div>
        <FilterDropdown label="Property" value={propertyId} onChange={(v) => { setPropertyId(v); setUnitFilter('all'); setPage(1); }} options={(properties || []).map((p) => ({ value: p.id, label: p.name }))} />
        <FilterDropdown label="Unit" value={unitFilter} onChange={(v) => { setUnitFilter(v); setPage(1); }} options={unitOptions} />
      </div>

      <DataTable columns={columns} rows={filtered} onRowClick={setSelectedTenant} page={page} pageSize={8} onPageChange={setPage} />

      {selectedTenant && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div className="fixed inset-0 bg-slate-900/50" onClick={() => setSelectedTenant(null)} />
          <aside className="relative z-10 flex h-full w-full max-w-md flex-col bg-[#F8FAFC] shadow-2xl">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4">
              <div><h2 className="text-base font-semibold text-[#0F172A]">{selectedTenant.name}</h2><p className="text-xs text-[#64748B]">{selectedTenant.propertyName} · Unit {selectedTenant.unitNumber}</p></div>
              <button type="button" onClick={() => setSelectedTenant(null)}><X className="h-5 w-5 text-[#64748B]" /></button>
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <p><strong>Occupancy:</strong> {selectedTenant.occupancyStatus}</p>
                <p><strong>Move-In Date:</strong> {formatDate(selectedTenant.moveInDate)}</p>
                <p><strong>Contact (Masked):</strong> {selectedTenant.contactDisplay}</p>
                <p><strong>Email (Masked):</strong> {selectedTenant.emailDisplay}</p>
              </div>
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <h3 className="font-semibold uppercase text-[#64748B]">Complaint History ({selectedTenant.complaints?.length || 0})</h3>
                {selectedTenant.complaints?.length ? selectedTenant.complaints.map((c) => (
                  <Link key={c.id} to={`/manager/complaints/${c.id}`} className="block rounded-lg bg-[#F8FAFC] p-2.5 hover:bg-blue-50">
                    <span className="font-semibold text-[#2563EB]">{c.id}</span> — {c.title}
                  </Link>
                )) : <p className="text-[#64748B]">No complaints submitted by this tenant.</p>}
              </div>
            </div>
          </aside>
        </div>
      )}
      <CreateTenantModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        properties={properties || []}
        units={units || []}
        onCreate={(payload) => managerPropertyService.createTenant(payload)}
        onCreated={async () => {
          await Promise.all([refetch(), refetchUnits()]);
        }}
      />
    </div>
  );
}
