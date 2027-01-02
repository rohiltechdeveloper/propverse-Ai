import { useEffect, useState } from 'react';
import { Calendar, Download, Loader2, MessageSquare, Plus, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';
import { AiResultCard } from '../../components/common/AiResultCard';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';
import { brokerService } from '../../services/brokerService';

export function BrokerEnquiriesPage() {
  const [tab, setTab] = useState('enquiries');
  const [enquiries, setEnquiries] = useState([]);
  const [viewings, setViewings] = useState([]);
  const [assignments, setAssignments] = useState([]);
  const [aiOut, setAiOut] = useState(null);
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [scheduling, setScheduling] = useState(false);
  const [form, setForm] = useState({
    property_id: '',
    client_reference: '',
    preferred_date: '',
    preferred_time: '11:00',
    viewing_mode: 'IN_PERSON',
    client_notes: '',
  });

  const load = async () => {
    const [e, v, a] = await Promise.all([
      brokerService.listEnquiries().catch(() => []),
      brokerService.listViewings().catch(() => []),
      brokerService.listAssignments().catch(() => []),
    ]);
    setEnquiries(e);
    setViewings(v);
    setAssignments(a.filter((x) => String(x.status).toLowerCase() === 'active'));
  };

  useEffect(() => {
    let active = true;
    Promise.all([
      brokerService.listEnquiries().catch(() => []),
      brokerService.listViewings().catch(() => []),
      brokerService.listAssignments().catch(() => []),
    ]).then(([e, v, a]) => {
      if (!active) return;
      setEnquiries(e);
      setViewings(v);
      setAssignments(a.filter((x) => String(x.status).toLowerCase() === 'active'));
    });
    return () => {
      active = false;
    };
  }, []);

  const handleSchedule = async (e) => {
    e.preventDefault();
    if (!form.property_id) {
      toast.error('Please select a property.');
      return;
    }
    setScheduling(true);
    try {
      await brokerService.createViewing({
        property_id: Number(form.property_id),
        client_reference: form.client_reference.trim() || undefined,
        preferred_date: form.preferred_date || undefined,
        preferred_time: form.preferred_time || undefined,
        viewing_mode: form.viewing_mode,
        client_notes: form.client_notes.trim() || undefined,
      });
      toast.success('Viewing scheduled!');
      setScheduleOpen(false);
      setForm({ property_id: '', client_reference: '', preferred_date: '', preferred_time: '11:00', viewing_mode: 'IN_PERSON', client_notes: '' });
      setTab('viewings');
      load();
    } catch (err) {
      toast.error(err?.message || 'Unable to schedule viewing.');
    } finally {
      setScheduling(false);
    }
  };

  const handleDownloadIcs = async (viewingId) => {
    try {
      const blob = await brokerService.downloadViewingIcs(viewingId);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `viewing-${viewingId}.ics`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      toast.error(err?.message || 'Unable to download calendar invite.');
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Enquiries & Viewings"
        subtitle="Score buyer/tenant leads with AI Lead Intelligence, schedule viewings, and export .ics calendar invites."
        actions={
          <button
            type="button"
            onClick={() => setScheduleOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#059669] px-4 py-2 text-xs font-semibold text-white hover:bg-[#047857]"
          >
            <Plus className="h-4 w-4" /> Schedule Viewing
          </button>
        }
      />

      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => setTab('enquiries')}
          className={`rounded-xl border px-3.5 py-1.5 text-xs font-semibold ${
            tab === 'enquiries' ? 'border-[#0F2442] bg-[#0F2442] text-white' : 'border-[#E5E7EB] bg-white text-[#64748B]'
          }`}
        >
          Enquiries ({enquiries.length})
        </button>
        <button
          type="button"
          onClick={() => setTab('viewings')}
          className={`rounded-xl border px-3.5 py-1.5 text-xs font-semibold ${
            tab === 'viewings' ? 'border-[#0F2442] bg-[#0F2442] text-white' : 'border-[#E5E7EB] bg-white text-[#64748B]'
          }`}
        >
          Viewings ({viewings.length})
        </button>
      </div>

      {aiOut && <AiResultCard title={aiOut.title} data={aiOut.data} onClose={() => setAiOut(null)} />}

      {tab === 'enquiries' && (
        <section className="space-y-3">
          {enquiries.length === 0 ? (
            <EmptyState icon={MessageSquare} title="No enquiries yet" description="Assigned property enquiries appear here." />
          ) : (
            enquiries.map((eq) => (
              <div key={eq.id} className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[#E5E7EB] bg-white p-4">
                <div>
                  <p className="text-sm font-bold text-[#0F172A]">Enquiry #{eq.id} · Property #{eq.property_id}</p>
                  <p className="text-xs text-[#64748B]">{eq.message || eq.status}</p>
                </div>
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      const data = await brokerService.analyzeEnquiry(eq.id);
                      setAiOut({ title: `AI Lead Intelligence — Enquiry #${eq.id}`, data });
                      toast.success('Lead analysis completed.');
                    } catch (err) {
                      toast.error(err?.message || 'Lead AI unavailable.');
                    }
                  }}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-3 py-1.5 text-xs font-semibold text-white"
                >
                  <Sparkles className="h-3.5 w-3.5 text-[#34D399]" /> Analyze Lead (AI)
                </button>
              </div>
            ))
          )}
        </section>
      )}

      {tab === 'viewings' && (
        <section className="space-y-3">
          {viewings.length === 0 ? (
            <EmptyState icon={Calendar} title="No viewings scheduled" description="Click Schedule Viewing to book a property tour." />
          ) : (
            viewings.map((v) => (
              <div key={v.id} className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[#E5E7EB] bg-white p-4">
                <div>
                  <p className="text-sm font-bold text-[#0F172A]">
                    Viewing #{v.id} · Property #{v.property_id}
                  </p>
                  <p className="text-xs text-[#64748B]">
                    Status: {v.status} · Mode: {v.viewing_mode || 'IN_PERSON'} · {v.preferred_date || ''} {v.preferred_time || ''}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => handleDownloadIcs(v.id)}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#E5E7EB] px-2.5 py-1.5 text-xs font-semibold text-[#0F2442]"
                  >
                    <Download className="h-3.5 w-3.5" /> .ics
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        await brokerService.confirmViewing(v.id);
                        toast.success('Viewing confirmed (forwarded to Owner).');
                        load();
                      } catch (err) {
                        toast.error(err?.message || 'Unable to confirm viewing.');
                      }
                    }}
                    className="rounded-lg bg-[#059669] px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    Confirm
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        await brokerService.rejectViewing(v.id);
                        toast.success('Viewing rejected.');
                        load();
                      } catch (err) {
                        toast.error(err?.message || 'Unable to reject viewing.');
                      }
                    }}
                    className="rounded-lg border border-red-200 bg-red-50 px-3 py-1.5 text-xs font-semibold text-red-700"
                  >
                    Reject
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        await brokerService.cancelViewing(v.id);
                        toast.success('Viewing cancelled.');
                        load();
                      } catch (err) {
                        toast.error(err?.message || 'Unable to cancel viewing.');
                      }
                    }}
                    className="rounded-lg border border-[#E5E7EB] px-2.5 py-1.5 text-xs font-semibold text-[#64748B]"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            ))
          )}
        </section>
      )}

      {scheduleOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form onSubmit={handleSchedule} className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-[#0F2442]">Schedule Property Viewing</h2>
              <button type="button" onClick={() => setScheduleOpen(false)}><X className="h-5 w-5 text-[#64748B]" /></button>
            </div>
            <select required value={form.property_id} onChange={(e) => setForm((p) => ({ ...p, property_id: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs">
              <option value="">Select assigned property...</option>
              {assignments.map((a) => (
                <option key={a.id} value={a.property_id}>Property #{a.property_id}{(a.property_name || a.property_title) ? ` — ${a.property_name || a.property_title}` : ''}</option>
              ))}
            </select>
            <input placeholder="Client name / ref" value={form.client_reference} onChange={(e) => setForm((p) => ({ ...p, client_reference: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs" />
            <div className="grid grid-cols-2 gap-3">
              <input type="date" value={form.preferred_date} onChange={(e) => setForm((p) => ({ ...p, preferred_date: e.target.value }))} className="h-9 rounded-lg border border-[#E2E8F0] px-2.5 text-xs" />
              <input type="time" value={form.preferred_time} onChange={(e) => setForm((p) => ({ ...p, preferred_time: e.target.value }))} className="h-9 rounded-lg border border-[#E2E8F0] px-2.5 text-xs" />
            </div>
            <select value={form.viewing_mode} onChange={(e) => setForm((p) => ({ ...p, viewing_mode: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs">
              <option value="IN_PERSON">In Person</option>
              <option value="VIRTUAL">Virtual Tour</option>
            </select>
            <textarea rows={2} placeholder="Client notes (optional)" value={form.client_notes} onChange={(e) => setForm((p) => ({ ...p, client_notes: e.target.value }))} className="w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setScheduleOpen(false)} className="rounded-lg border border-[#E5E7EB] px-3.5 py-1.5 text-xs font-semibold">Cancel</button>
              <button type="submit" disabled={scheduling} className="inline-flex items-center gap-1 rounded-lg bg-[#059669] px-4 py-1.5 text-xs font-semibold text-white">
                {scheduling && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Schedule
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
