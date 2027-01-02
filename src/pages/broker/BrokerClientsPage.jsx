import { useEffect, useState } from 'react';
import { CheckCircle2, Loader2, Plus, Sparkles, Users, X, XCircle } from 'lucide-react';
import { toast } from 'sonner';
import { AiResultCard } from '../../components/common/AiResultCard';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';
import { StatCard } from '../../components/common/StatCard';
import { brokerService } from '../../services/brokerService';

export function BrokerClientsPage() {
  const [tasks, setTasks] = useState([]);
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState('all');
  const [aiDraft, setAiDraft] = useState(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ title: '', client_reference: '', priority: 'MEDIUM', description: '' });

  const reload = async () => {
    const [items, sum] = await Promise.all([
      brokerService.listFollowups().catch(() => []),
      brokerService.getFollowupSummary().catch(() => null),
    ]);
    setTasks(items);
    setSummary(sum);
  };

  useEffect(() => {
    let active = true;
    Promise.all([
      brokerService.listFollowups().catch(() => []),
      brokerService.getFollowupSummary().catch(() => null),
    ])
      .then(([items, sum]) => {
        if (!active) return;
        setTasks(items);
        setSummary(sum);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const handleCreate = async (e) => {
    e.preventDefault();
    setCreating(true);
    try {
      await brokerService.createFollowup({
        title: form.title.trim(),
        client_reference: form.client_reference.trim() || 'client-unspecified',
        priority: form.priority,
        description: form.description.trim() || undefined,
      });
      toast.success('Follow-up task created.');
      setCreateOpen(false);
      setForm({ title: '', client_reference: '', priority: 'MEDIUM', description: '' });
      reload();
    } catch (err) {
      toast.error(err?.message || 'Unable to create follow-up.');
    } finally {
      setCreating(false);
    }
  };

  const filtered = tasks.filter((t) =>
    filter === 'all' ? true : String(t.status || '').toLowerCase() === filter
  );

  return (
    <div className="space-y-5">
      <PageHeader
        title="Clients & Follow-Ups"
        subtitle="Track buyer/tenant follow-up SLAs, create reminders, and generate AI Communication drafts."
        actions={
          <button
            type="button"
            onClick={() => setCreateOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#059669] px-4 py-2 text-xs font-semibold text-white hover:bg-[#047857]"
          >
            <Plus className="h-4 w-4" /> New Follow-Up
          </button>
        }
      />

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <StatCard label="Total Tasks" value={summary?.total ?? tasks.length} icon={Users} />
        <StatCard label="Pending" value={summary?.pending ?? tasks.filter((t) => String(t.status).toLowerCase() === 'pending').length} icon={Sparkles} />
        <StatCard label="Overdue" value={summary?.overdue ?? tasks.filter((t) => String(t.status).toLowerCase() === 'overdue').length} icon={XCircle} />
        <StatCard label="Completed" value={summary?.completed ?? tasks.filter((t) => String(t.status).toLowerCase() === 'completed').length} icon={CheckCircle2} />
      </div>

      <div className="flex flex-wrap gap-2">
        {['all', 'pending', 'overdue', 'completed', 'dismissed'].map((k) => (
          <button
            key={k}
            type="button"
            onClick={() => setFilter(k)}
            className={`rounded-xl border px-3 py-1.5 text-xs font-semibold capitalize ${
              filter === k ? 'border-[#0F2442] bg-[#0F2442] text-white' : 'border-[#E5E7EB] bg-white text-[#64748B]'
            }`}
          >
            {k}
          </button>
        ))}
      </div>

      {aiDraft && (
        <AiResultCard title={aiDraft.title} data={aiDraft.data} onClose={() => setAiDraft(null)} />
      )}

      {loading ? (
        <div className="text-xs text-[#64748B]">Loading follow-ups...</div>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={Users}
          title="No follow-up tasks"
          description="Follow-ups created from qualified leads and viewing events appear here automatically."
        />
      ) : (
        <div className="space-y-3">
          {filtered.map((t) => (
            <div key={t.id} className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[#E5E7EB] bg-white p-4">
              <div>
                <p className="text-sm font-bold text-[#0F172A]">{t.title || `Follow-up #${t.id}`}</p>
                <p className="text-xs text-[#64748B]">
                  {t.client_reference ? `${t.client_reference} · ` : ''}Priority: {t.priority || 'MEDIUM'} · Status: {t.status} · Due: {t.due_at || '—'}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      const data = await brokerService.suggestFollowupMessage(t.id);
                      setAiDraft({ title: `AI Message Draft — Task #${t.id}`, data });
                      toast.success('AI draft generated.');
                    } catch (err) {
                      toast.error(err?.message || 'Communication AI unavailable.');
                    }
                  }}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-3 py-1.5 text-xs font-semibold text-white"
                >
                  <Sparkles className="h-3.5 w-3.5 text-[#34D399]" /> Suggest Message
                </button>
                {String(t.status).toLowerCase() !== 'completed' && (
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        await brokerService.completeFollowup(t.id);
                        toast.success('Follow-up completed.');
                        reload();
                      } catch (err) {
                        toast.error(err?.message || 'Unable to complete.');
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg bg-[#059669] px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" /> Complete
                  </button>
                )}
                {String(t.status).toLowerCase() !== 'dismissed' && String(t.status).toLowerCase() !== 'completed' && (
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        await brokerService.dismissFollowup(t.id);
                        toast.success('Follow-up dismissed.');
                        reload();
                      } catch (err) {
                        toast.error(err?.message || 'Unable to dismiss.');
                      }
                    }}
                    className="rounded-lg border border-[#E5E7EB] px-3 py-1.5 text-xs font-semibold text-[#64748B]"
                  >
                    Dismiss
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {createOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form onSubmit={handleCreate} className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-[#0F2442]">New Follow-Up Task</h2>
              <button type="button" onClick={() => setCreateOpen(false)}><X className="h-5 w-5 text-[#64748B]" /></button>
            </div>
            <input required placeholder="Task title *" value={form.title} onChange={(e) => setForm((p) => ({ ...p, title: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs" />
            <input placeholder="Client name / reference" value={form.client_reference} onChange={(e) => setForm((p) => ({ ...p, client_reference: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs" />
            <select value={form.priority} onChange={(e) => setForm((p) => ({ ...p, priority: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs">
              <option value="LOW">Low Priority</option>
              <option value="MEDIUM">Medium Priority</option>
              <option value="HIGH">High Priority</option>
            </select>
            <textarea rows={2} placeholder="Notes (optional)" value={form.description} onChange={(e) => setForm((p) => ({ ...p, description: e.target.value }))} className="w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setCreateOpen(false)} className="rounded-lg border border-[#E5E7EB] px-3.5 py-1.5 text-xs font-semibold">Cancel</button>
              <button type="submit" disabled={creating} className="inline-flex items-center gap-1 rounded-lg bg-[#059669] px-4 py-1.5 text-xs font-semibold text-white">
                {creating && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Create Task
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
