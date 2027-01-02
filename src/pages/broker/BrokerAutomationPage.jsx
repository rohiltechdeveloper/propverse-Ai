import { useEffect, useState } from 'react';
import { Activity, RefreshCw, RotateCcw } from 'lucide-react';
import { toast } from 'sonner';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';
import { brokerService } from '../../services/brokerService';

export function BrokerAutomationPage() {
  const [events, setEvents] = useState([]);
  const [runs, setRuns] = useState([]);
  const [loading, setLoading] = useState(true);

  const reload = async () => {
    setLoading(true);
    try {
      const [ev, rn] = await Promise.all([
        brokerService.listAutomationEvents().catch(() => []),
        brokerService.listAutomationRuns().catch(() => []),
      ]);
      setEvents(ev);
      setRuns(rn);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    let active = true;
    Promise.all([
      brokerService.listAutomationEvents().catch(() => []),
      brokerService.listAutomationRuns().catch(() => []),
    ])
      .then(([ev, rn]) => {
        if (!active) return;
        setEvents(ev);
        setRuns(rn);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Automation & AI Runs"
        subtitle="Inspect Broker Automation outbox events, LangGraph/AI workflow executions, and retry failed jobs."
        actions={
          <button
            type="button"
            onClick={reload}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E5E7EB] bg-white px-3.5 py-2 text-xs font-semibold text-[#0F2442] hover:bg-[#F8FAFC]"
          >
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </button>
        }
      />

      <section className="space-y-3">
        <h2 className="text-sm font-bold text-[#0F172A]">AI & Workflow Runs ({runs.length})</h2>
        {loading ? (
          <div className="text-xs text-[#64748B]">Loading runs...</div>
        ) : runs.length === 0 ? (
          <EmptyState icon={Activity} title="No automation runs yet" description="Lead, listing, viewing, and trust automation runs appear here automatically." />
        ) : (
          <div className="space-y-2">
            {runs.map((r) => (
              <div key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#E5E7EB] bg-white px-4 py-3 text-xs">
                <div>
                  <p className="font-bold text-[#0F172A]">Run #{r.id} · {r.handler_name || r.workflow_name || r.event_type}</p>
                  <p className="text-[#64748B]">Status: {r.status}{r.error_message ? ` · ${r.error_message}` : ''}</p>
                </div>
                {String(r.status).toLowerCase() === 'failed' && (
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        await brokerService.retryAutomationRun(r.id);
                        toast.success(`Run #${r.id} queued for retry.`);
                        reload();
                      } catch (err) {
                        toast.error(err?.message || 'Retry failed.');
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-3 py-1.5 font-semibold text-white"
                  >
                    <RotateCcw className="h-3 w-3" /> Retry
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-bold text-[#0F172A]">Recent Outbox Events ({events.length})</h2>
        {events.length === 0 ? (
          <div className="rounded-2xl border border-[#E5E7EB] bg-white p-4 text-xs text-[#64748B]">
            No automation events recorded yet.
          </div>
        ) : (
          <div className="space-y-2">
            {events.map((ev) => (
              <div key={ev.id} className="rounded-xl border border-[#E5E7EB] bg-white px-4 py-3 text-xs flex flex-wrap justify-between gap-2">
                <span className="font-semibold text-[#0F172A]">{ev.event_type} (#{ev.id})</span>
                <span className="text-[#64748B]">Property #{ev.property_id || '—'} · {ev.status}</span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
