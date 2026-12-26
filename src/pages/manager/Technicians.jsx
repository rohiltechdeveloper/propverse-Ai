import { useMemo, useState } from 'react';
import { Phone, Wrench, X } from 'lucide-react';
import { toast } from 'sonner';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TECHNICIAN_SPECIALTIES } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerRepairService } from '../../services/managerRepairService';
import { managerTechnicianService } from '../../services/managerTechnicianService';

export function Technicians() {
  const { data: technicians, loading, error, refetch } = useAsyncData(() => managerTechnicianService.getTechnicians(), []);
  const { data: repairs, refetch: refetchRepairs } = useAsyncData(() => managerRepairService.getRepairs(), []);

  const [search, setSearch] = useState('');
  const [specialty, setSpecialty] = useState('all');
  const [availability, setAvailability] = useState('all');
  const [selectedTech, setSelectedTech] = useState(null);
  const [assignModalTech, setAssignModalTech] = useState(null);
  const [targetRepairId, setTargetRepairId] = useState('');

  const eligibleRepairs = useMemo(
    () => (repairs || []).filter((r) => ['awaiting_assignment', 'assigned'].includes(r.status)),
    [repairs]
  );

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (technicians || []).filter((t) => {
      const okQ = !q || t.name.toLowerCase().includes(q) || t.specialty.toLowerCase().includes(q) || t.workArea.toLowerCase().includes(q);
      const okSpec = specialty === 'all' || t.specialty === specialty;
      const okAvail = availability === 'all' || t.availability === availability;
      return okQ && okSpec && okAvail;
    });
  }, [technicians, search, specialty, availability]);

  const handleAssign = async (e) => {
    e.preventDefault();
    if (!targetRepairId || !assignModalTech) return;
    try {
      await managerRepairService.assignTechnician(targetRepairId, { technicianId: assignModalTech.id, note: 'Assigned from Technicians Directory' });
      toast.success(`Assigned ${assignModalTech.name} to ${targetRepairId}`);
      setAssignModalTech(null);
      setTargetRepairId('');
      await Promise.all([refetch(), refetchRepairs()]);
    } catch (err) {
      toast.error(err?.message);
    }
  };

  if (loading) return <LoadingSkeleton variant="cards" count={6} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader title="Technicians Directory" subtitle="Coordinate trades specialists for your assigned properties. No fabricated AI match scores." />

      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs sm:grid-cols-4">
        <div className="sm:col-span-2 flex flex-col justify-end">
          <SearchInput value={search} onChange={setSearch} placeholder="Search technician, specialty, or work area..." />
        </div>
        <FilterDropdown label="Specialization" value={specialty} onChange={setSpecialty} options={TECHNICIAN_SPECIALTIES.map((s) => ({ value: s, label: s }))} />
        <FilterDropdown label="Availability" value={availability} onChange={setAvailability} options={[{ value: 'Available', label: 'Available' }, { value: 'On Job', label: 'On Job' }, { value: 'Off Duty', label: 'Off Duty' }]} />
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
        {filtered.map((t) => (
          <article key={t.id} className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs flex flex-col justify-between gap-4">
            <div className="space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-3">
                  <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-blue-50 text-sm font-bold text-[#2563EB]">{t.initials}</span>
                  <div>
                    <h3 className="text-sm font-semibold text-[#0F172A]">{t.name}</h3>
                    <p className="text-xs text-[#64748B]">{t.specialty}</p>
                  </div>
                </div>
                <StatusBadge status={t.availability === 'Available' ? 'Active' : t.availability === 'On Job' ? 'in_progress' : 'submitted'} labelOverride={t.availability} />
              </div>
              <div className="text-xs text-[#64748B] space-y-1">
                <p><strong className="text-[#0F172A]">Certification:</strong> {t.certification}</p>
                <p><strong className="text-[#0F172A]">Work Area:</strong> {t.workArea}</p>
                <p className="inline-flex items-center gap-1"><Phone className="h-3 w-3" /> {t.workPhone}</p>
              </div>
              <div className="grid grid-cols-2 gap-2 rounded-lg bg-[#F8FAFC] border border-[#E2E8F0] p-2.5 text-center text-xs">
                <div><p className="text-[#64748B]">Active Jobs</p><p className="font-semibold text-[#0F172A]">{t.activeJobCount}</p></div>
                <div><p className="text-[#64748B]">Completed</p><p className="font-semibold text-[#0F172A]">{t.completedJobs}</p></div>
              </div>
            </div>
            <div className="flex gap-2 border-t border-[#E2E8F0] pt-3">
              <button type="button" onClick={() => setSelectedTech(t)} className="flex-1 rounded-lg border border-[#E2E8F0] py-1.5 text-xs font-medium hover:bg-slate-50">Profile</button>
              <button type="button" onClick={() => { setAssignModalTech(t); setTargetRepairId(eligibleRepairs[0]?.id || ''); }} className="flex-1 inline-flex items-center justify-center gap-1 rounded-lg bg-[#2563EB] py-1.5 text-xs font-semibold text-white hover:bg-[#1D4ED8]">
                <Wrench className="h-3.5 w-3.5" /> Assign Job
              </button>
            </div>
          </article>
        ))}
      </div>

      {selectedTech && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div className="fixed inset-0 bg-slate-900/50" onClick={() => setSelectedTech(null)} />
          <aside className="relative z-10 flex h-full w-full max-w-md flex-col bg-[#F8FAFC] shadow-2xl">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4">
              <div><h2 className="text-base font-semibold text-[#0F172A]">{selectedTech.name}</h2><p className="text-xs text-[#64748B]">{selectedTech.specialty}</p></div>
              <button type="button" onClick={() => setSelectedTech(null)}><X className="h-5 w-5 text-[#64748B]" /></button>
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-1.5">
                <p><strong>Skills:</strong> {selectedTech.secondarySkills?.join(', ')}</p>
                <p><strong>Certification:</strong> {selectedTech.certification}</p>
                <p><strong>Avg Resolution:</strong> {selectedTech.avgResolutionHours} hrs</p>
              </div>
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <h3 className="font-semibold uppercase text-[#64748B]">Active & Recent Jobs ({selectedTech.recentHistory?.length || 0})</h3>
                {(selectedTech.recentHistory || []).map((j) => (
                  <div key={j.id} className="rounded-lg bg-[#F8FAFC] p-2.5 flex justify-between items-center gap-2">
                    <div><p className="font-semibold text-[#0F172A]">{j.id}</p><p className="text-[#64748B]">{j.description}</p></div>
                    <StatusBadge status={j.status} />
                  </div>
                ))}
              </div>
            </div>
          </aside>
        </div>
      )}

      {assignModalTech && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-md rounded-xl border border-[#E2E8F0] bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] px-5 py-4">
              <h2 className="text-base font-semibold text-[#0F172A]">Assign {assignModalTech.name}</h2>
              <button type="button" onClick={() => setAssignModalTech(null)}><X className="h-4 w-4 text-[#64748B]" /></button>
            </div>
            <form onSubmit={handleAssign} className="p-5 space-y-4 text-xs">
              <div>
                <label className="block font-medium text-[#0F172A]">Eligible Repair Job</label>
                <select value={targetRepairId} onChange={(e) => setTargetRepairId(e.target.value)} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-xs">
                  {eligibleRepairs.map((r) => (
                    <option key={r.id} value={r.id}>{r.id} — {r.propertyName} ({r.status})</option>
                  ))}
                </select>
              </div>
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setAssignModalTech(null)} className="rounded-lg border border-[#E2E8F0] px-3 py-1.5">Cancel</button>
                <button type="submit" disabled={!targetRepairId} className="rounded-lg bg-[#2563EB] px-3.5 py-1.5 font-semibold text-white disabled:opacity-50">Confirm Dispatch</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
