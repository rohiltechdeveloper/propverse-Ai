import { useMemo, useState } from 'react';
import { X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { DataTable } from '../../components/common/DataTable';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerPropertyService } from '../../services/managerPropertyService';
import { formatDate } from '../../utils/formatters';

export function Units() {
  const { data: units, loading, error, refetch } = useAsyncData(() => managerPropertyService.getUnits(), []);
  const { data: properties } = useAsyncData(() => managerPropertyService.getAssignedProperties(), []);

  const [search, setSearch] = useState('');
  const [propertyId, setPropertyId] = useState('all');
  const [occupancy, setOccupancy] = useState('all');
  const [selectedUnit, setSelectedUnit] = useState(null);
  const [page, setPage] = useState(1);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (units || []).filter((u) => {
      const okSearch = !q || u.unitNumber.toLowerCase().includes(q) || u.propertyName.toLowerCase().includes(q) || (u.tenant?.name || '').toLowerCase().includes(q);
      const okProp = propertyId === 'all' || u.propertyId === propertyId;
      const okOcc = occupancy === 'all' || (occupancy === 'occupied' ? u.occupied : !u.occupied);
      return okSearch && okProp && okOcc;
    });
  }, [units, search, propertyId, occupancy]);

  const columns = [
    { key: 'unitNumber', label: 'Unit', render: (r) => <span className="font-semibold text-[#2563EB]">{r.unitNumber}</span> },
    { key: 'propertyName', label: 'Property' },
    { key: 'floor', label: 'Floor' },
    { key: 'unitType', label: 'Unit Type' },
    { key: 'occupied', label: 'Occupancy', render: (r) => <StatusBadge status={r.occupied ? 'Active' : 'submitted'} labelOverride={r.occupied ? 'Occupied' : 'Vacant'} /> },
    { key: 'tenant', label: 'Tenant', render: (r) => r.tenant?.name || <span className="text-[#94A3B8]">Vacant</span> },
    { key: 'activeComplaintsCount', label: 'Active Complaints', render: (r) => <span className={r.activeComplaintsCount > 0 ? 'font-semibold text-[#DC2626]' : 'text-[#64748B]'}>{r.activeComplaintsCount}</span> },
    { key: 'maintenanceStatus', label: 'Maintenance Status', render: (r) => <StatusBadge status={r.maintenanceStatus === 'Good' ? 'Good' : r.maintenanceStatus === 'Critical Issue' ? 'high' : 'pending'} labelOverride={r.maintenanceStatus} /> },
    { key: 'actions', label: 'Actions', render: (r) => <button type="button" onClick={(e) => { e.stopPropagation(); setSelectedUnit(r); }} className="rounded border border-[#E2E8F0] px-2.5 py-1 text-xs font-medium hover:bg-slate-50">Details</button> },
  ];

  if (loading) return <LoadingSkeleton variant="table" count={6} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader title="Units Management" subtitle="Operational status, occupancy, complaint history, and related assets across assigned units. No rental billing data." />

      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs sm:grid-cols-4">
        <div className="sm:col-span-2 flex flex-col justify-end">
          <SearchInput value={search} onChange={(v) => { setSearch(v); setPage(1); }} placeholder="Search unit, property, or tenant..." />
        </div>
        <FilterDropdown label="Property" value={propertyId} onChange={(v) => { setPropertyId(v); setPage(1); }} options={(properties || []).map((p) => ({ value: p.id, label: p.name }))} />
        <FilterDropdown label="Occupancy" value={occupancy} onChange={(v) => { setOccupancy(v); setPage(1); }} options={[{ value: 'occupied', label: 'Occupied' }, { value: 'vacant', label: 'Vacant' }]} />
      </div>

      <DataTable columns={columns} rows={filtered} onRowClick={setSelectedUnit} page={page} pageSize={8} onPageChange={setPage} />

      {selectedUnit && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div className="fixed inset-0 bg-slate-900/50" onClick={() => setSelectedUnit(null)} />
          <aside className="relative z-10 flex h-full w-full max-w-lg flex-col bg-[#F8FAFC] shadow-2xl">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4">
              <div><h2 className="text-base font-semibold text-[#0F172A]">Unit {selectedUnit.unitNumber}</h2><p className="text-xs text-[#64748B]">{selectedUnit.propertyName} · Floor {selectedUnit.floor}</p></div>
              <button type="button" onClick={() => setSelectedUnit(null)}><X className="h-5 w-5 text-[#64748B]" /></button>
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <h3 className="font-semibold uppercase text-[#64748B]">Unit Information</h3>
                <p><strong>Type:</strong> {selectedUnit.unitType} ({selectedUnit.areaSqFt} sq.ft)</p>
                <p><strong>Current Tenant:</strong> {selectedUnit.tenant?.name || 'Vacant'}</p>
                <p><strong>Maintenance Status:</strong> {selectedUnit.maintenanceStatus}</p>
              </div>
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <h3 className="font-semibold uppercase text-[#64748B]">Previous Occupancy Records</h3>
                {selectedUnit.previousOccupants?.length ? selectedUnit.previousOccupants.map((o) => <p key={o}>{o}</p>) : <p className="text-[#64748B]">No prior occupancy logs.</p>}
              </div>
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <h3 className="font-semibold uppercase text-[#64748B]">Unit Complaints ({selectedUnit.complaints?.length || 0})</h3>
                {selectedUnit.complaints?.length ? selectedUnit.complaints.map((c) => (
                  <Link key={c.id} to={`/manager/complaints/${c.id}`} className="block rounded-lg bg-[#F8FAFC] p-2.5 hover:bg-blue-50">
                    <span className="font-semibold text-[#2563EB]">{c.id}</span> — {c.title}
                  </Link>
                )) : <p className="text-[#64748B]">No complaints logged for this unit.</p>}
              </div>
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <h3 className="font-semibold uppercase text-[#64748B]">Property Maintenance History</h3>
                {(selectedUnit.maintenanceHistory || []).slice(0, 4).map((m) => (
                  <div key={m.id} className="rounded-lg bg-[#F8FAFC] p-2.5">
                    <p className="font-medium text-[#0F172A]">{m.title}</p>
                    <p className="text-[#64748B]">{m.recordType} · {formatDate(m.date)}</p>
                  </div>
                ))}
              </div>
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
