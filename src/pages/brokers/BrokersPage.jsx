import { useState } from 'react';
import { Briefcase, Loader2, Plus, UserMinus, X } from 'lucide-react';
import { toast } from 'sonner';
import { EmptyState } from '../../components/common/EmptyState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { useAsyncData } from '../../hooks/useAsyncData';
import { marketplaceService } from '../../services/marketplaceService';
import { propertyService } from '../../services/propertyService';

export function BrokersPage() {
  const brokersRes = useAsyncData(() => marketplaceService.listBrokers(), []);
  const assignmentsRes = useAsyncData(() => marketplaceService.listBrokerAssignments(), []);
  const propertiesRes = useAsyncData(() => propertyService.getProperties(), []);

  const [inviteOpen, setInviteOpen] = useState(false);
  const [assignOpen, setAssignOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [inviteForm, setInviteForm] = useState({ name: '', email: '', phone: '', agency_name: '' });
  const [assignForm, setAssignForm] = useState({ property_id: '', broker_id: '', notes: '' });

  const brokers = brokersRes.data || [];
  const assignments = assignmentsRes.data || [];
  const properties = propertiesRes.data || [];

  const handleInvite = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await marketplaceService.inviteBroker({
        name: inviteForm.name.trim(),
        email: inviteForm.email.trim(),
        phone: inviteForm.phone.trim() || undefined,
        agency_name: inviteForm.agency_name.trim() || undefined,
      });
      toast.success('Broker invited!');
      setInviteOpen(false);
      setInviteForm({ name: '', email: '', phone: '', agency_name: '' });
      brokersRes.refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to invite broker.');
    } finally {
      setBusy(false);
    }
  };

  const handleAssign = async (e) => {
    e.preventDefault();
    if (!assignForm.property_id || !assignForm.broker_id) {
      toast.error('Select both a property and a broker.');
      return;
    }
    setBusy(true);
    try {
      await marketplaceService.assignBrokerToProperty(Number(assignForm.property_id), {
        broker_id: Number(assignForm.broker_id),
        notes: assignForm.notes.trim() || undefined,
      });
      toast.success('Broker assigned to property.');
      setAssignOpen(false);
      setAssignForm({ property_id: '', broker_id: '', notes: '' });
      assignmentsRes.refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to assign broker.');
    } finally {
      setBusy(false);
    }
  };

  const handleEnd = async (id) => {
    try {
      await marketplaceService.endBrokerAssignment(id);
      toast.success('Broker assignment ended (history preserved).');
      assignmentsRes.refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to end assignment.');
    }
  };

  if (brokersRes.loading || assignmentsRes.loading) return <LoadingSkeleton variant="cards" count={2} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Broker Management"
        subtitle="Invite brokers, assign them to properties, and preserve full assignment history."
        actions={
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setAssignOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#059669] px-3.5 py-2 text-xs font-semibold text-white"
            >
              <Briefcase className="h-4 w-4" /> Assign to Property
            </button>
            <button
              type="button"
              onClick={() => setInviteOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#0F2442] px-3.5 py-2 text-xs font-semibold text-white"
            >
              <Plus className="h-4 w-4 text-[#34D399]" /> Invite Broker
            </button>
          </div>
        }
      />

      <section className="space-y-3">
        <h2 className="text-sm font-bold text-[#0F172A]">Brokers Directory ({brokers.length})</h2>
        {brokers.length === 0 ? (
          <EmptyState
            icon={Briefcase}
            title="No brokers yet"
            description="Invite a RERA-licensed broker to market and coordinate viewings for your listings."
          />
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {brokers.map((b) => (
              <div key={b.id || b.user_id} className="rounded-2xl border border-[#E5E7EB] bg-white p-4 shadow-xs space-y-1">
                <p className="text-sm font-bold text-[#0F172A]">{b.name || b.full_name}</p>
                <p className="text-xs text-[#64748B]">{b.email}</p>
                {b.agency_name && <p className="text-xs font-medium text-[#059669]">{b.agency_name}</p>}
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-bold text-[#0F172A]">Assignment History ({assignments.length})</h2>
        {assignments.length === 0 ? (
          <div className="rounded-2xl border border-[#E5E7EB] bg-white p-4 text-xs text-[#64748B]">
            No property-broker assignments yet.
          </div>
        ) : (
          <div className="space-y-2">
            {assignments.map((a) => (
              <div
                key={a.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#E5E7EB] bg-white px-4 py-3 text-xs"
              >
                <div>
                  <p className="font-semibold text-[#0F172A]">
                    Property #{a.property_id} ↔ Broker #{a.broker_id} {a.broker_name ? `(${a.broker_name})` : ''}
                  </p>
                  <p className="text-[#64748B]">Status: {a.status}</p>
                </div>
                {String(a.status).toLowerCase() === 'active' && (
                  <button
                    type="button"
                    onClick={() => handleEnd(a.id)}
                    className="inline-flex items-center gap-1 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1 font-semibold text-red-700"
                  >
                    <UserMinus className="h-3.5 w-3.5" /> End Assignment
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      {inviteOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form onSubmit={handleInvite} className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-[#0F2442]">Invite Broker</h2>
              <button type="button" onClick={() => setInviteOpen(false)}><X className="h-5 w-5 text-[#64748B]" /></button>
            </div>
            <input required placeholder="Full Name *" value={inviteForm.name} onChange={(e) => setInviteForm((p) => ({ ...p, name: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs" />
            <input required type="email" placeholder="Work Email *" value={inviteForm.email} onChange={(e) => setInviteForm((p) => ({ ...p, email: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs" />
            <input placeholder="Phone (+971...)" value={inviteForm.phone} onChange={(e) => setInviteForm((p) => ({ ...p, phone: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs" />
            <input placeholder="Agency / Brokerage Name" value={inviteForm.agency_name} onChange={(e) => setInviteForm((p) => ({ ...p, agency_name: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs" />
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setInviteOpen(false)} className="rounded-lg border border-[#E5E7EB] px-3 py-1.5 text-xs font-semibold">Cancel</button>
              <button type="submit" disabled={busy} className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-4 py-1.5 text-xs font-semibold text-white">
                {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Send Invite
              </button>
            </div>
          </form>
        </div>
      )}

      {assignOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form onSubmit={handleAssign} className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-[#0F2442]">Assign Broker to Property</h2>
              <button type="button" onClick={() => setAssignOpen(false)}><X className="h-5 w-5 text-[#64748B]" /></button>
            </div>
            <select required value={assignForm.property_id} onChange={(e) => setAssignForm((p) => ({ ...p, property_id: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs">
              <option value="">Select property...</option>
              {properties.map((p) => (
                <option key={p.id} value={p.id}>#{p.id} — {p.name}</option>
              ))}
            </select>
            <select required value={assignForm.broker_id} onChange={(e) => setAssignForm((p) => ({ ...p, broker_id: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs">
              <option value="">Select broker...</option>
              {brokers.map((b) => (
                <option key={b.id || b.user_id} value={b.user_id || b.id}>{b.name || b.full_name} ({b.email})</option>
              ))}
            </select>
            <textarea rows={2} placeholder="Assignment notes (optional)" value={assignForm.notes} onChange={(e) => setAssignForm((p) => ({ ...p, notes: e.target.value }))} className="w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setAssignOpen(false)} className="rounded-lg border border-[#E5E7EB] px-3 py-1.5 text-xs font-semibold">Cancel</button>
              <button type="submit" disabled={busy} className="inline-flex items-center gap-1 rounded-lg bg-[#059669] px-4 py-1.5 text-xs font-semibold text-white">
                {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Assign
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
