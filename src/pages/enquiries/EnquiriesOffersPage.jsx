import { useState } from 'react';
import {
  Calendar,
  CheckCircle2,
  Handshake,
  Loader2,
  MessageSquare,
  Scale,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { toast } from 'sonner';
import { EmptyState } from '../../components/common/EmptyState';
import { AiResultCard } from '../../components/common/AiResultCard';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { useAsyncData } from '../../hooks/useAsyncData';
import { marketplaceService } from '../../services/marketplaceService';

export function EnquiriesOffersPage() {
  const [tab, setTab] = useState('enquiries');
  const [busyId, setBusyId] = useState(null);
  const [aiPanel, setAiPanel] = useState(null);

  const enquiriesRes = useAsyncData(() => marketplaceService.listEnquiries(), []);
  const offersRes = useAsyncData(() => marketplaceService.listOffers(), []);
  const viewingsRes = useAsyncData(() => marketplaceService.listViewings().catch(() => []), []);
  const followupsRes = useAsyncData(() => marketplaceService.listFollowups().catch(() => []), []);

  const enquiries = enquiriesRes.data || [];
  const offers = offersRes.data || [];
  const viewings = viewingsRes.data || [];
  const followups = followupsRes.data || [];

  const runAction = async (key, fn, okMsg, refetch) => {
    setBusyId(key);
    try {
      const res = await fn();
      if (okMsg) toast.success(okMsg);
      if (refetch) refetch();
      return res;
    } catch (err) {
      toast.error(err?.message || 'Action failed.');
      return null;
    } finally {
      setBusyId(null);
    }
  };

  const uniqueOfferPropertyIds = [...new Set(offers.map((o) => o.property_id).filter(Boolean))];

  return (
    <div className="space-y-5">
      <PageHeader
        title="Enquiries, Offers & Viewings"
        subtitle="AI Lead Intelligence, Deal Intelligence & offer comparison, viewing approvals, and automated follow-ups."
      />

      <div className="flex flex-wrap items-center gap-2">
        {[
          ['enquiries', `Enquiries (${enquiries.length})`],
          ['offers', `Offers (${offers.length})`],
          ['viewings', `Viewings (${viewings.length})`],
          ['followups', `Follow-ups (${followups.length})`],
        ].map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => {
              setTab(k);
              setAiPanel(null);
            }}
            className={`rounded-xl border px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              tab === k
                ? 'border-[#0F2442] bg-[#0F2442] text-white'
                : 'border-[#E5E7EB] bg-white text-[#64748B]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {aiPanel && (
        <AiResultCard
          title={aiPanel.title}
          data={aiPanel.data}
          onClose={() => setAiPanel(null)}
        />
      )}

      {tab === 'enquiries' &&
        (enquiriesRes.loading ? (
          <LoadingSkeleton variant="cards" count={2} />
        ) : enquiries.length === 0 ? (
          <EmptyState
            icon={MessageSquare}
            title="No enquiries yet"
            description="Incoming buyer and tenant enquiries will appear here with AI Lead Intelligence scoring."
          />
        ) : (
          <div className="space-y-3">
            {enquiries.map((eq) => (
              <div key={eq.id} className="rounded-2xl border border-[#E5E7EB] bg-white p-4 shadow-xs space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="text-sm font-bold text-[#0F172A]">
                      Enquiry #{eq.id} · {eq.user_name || eq.lead_name || `User #${eq.user_id || eq.buyer_id}`}
                    </p>
                    <p className="text-xs text-[#64748B]">
                      Property #{eq.property_id} · Status: {eq.status || 'new'}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={busyId === `eq-${eq.id}`}
                    onClick={async () => {
                      const data = await runAction(
                        `eq-${eq.id}`,
                        () => marketplaceService.analyzeEnquiry(eq.id),
                        'AI Lead analysis completed.'
                      );
                      if (data) setAiPanel({ title: `AI Lead Intelligence — Enquiry #${eq.id}`, data });
                    }}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#0F2442] px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50"
                  >
                    {busyId === `eq-${eq.id}` ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5 text-[#34D399]" />
                    )}
                    Analyze Lead (AI)
                  </button>
                </div>
                {eq.message && <p className="text-xs text-[#475569]">{eq.message}</p>}
              </div>
            ))}
          </div>
        ))}

      {tab === 'offers' &&
        (offersRes.loading ? (
          <LoadingSkeleton variant="cards" count={2} />
        ) : offers.length === 0 ? (
          <EmptyState
            icon={Handshake}
            title="No offers yet"
            description="When buyers or tenants submit offers, compare them with AI Deal Intelligence and accept, counter, or reject."
          />
        ) : (
          <div className="space-y-3">
            {uniqueOfferPropertyIds.length > 0 && (
              <div className="flex flex-wrap items-center gap-2 rounded-xl border border-[#E5E7EB] bg-white p-3">
                <span className="text-xs font-semibold text-[#0F2442]">AI Multi-Offer Comparison:</span>
                {uniqueOfferPropertyIds.map((pid) => (
                  <button
                    key={pid}
                    type="button"
                    disabled={busyId === `cmp-${pid}`}
                    onClick={async () => {
                      const data = await runAction(
                        `cmp-${pid}`,
                        () => marketplaceService.compareOffers(pid),
                        `Compared offers for Property #${pid}.`
                      );
                      if (data) setAiPanel({ title: `Offer Comparison — Property #${pid}`, data });
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#059669]/30 bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-[#059669]"
                  >
                    <Scale className="h-3.5 w-3.5" /> Compare Property #{pid}
                  </button>
                ))}
              </div>
            )}
            {offers.map((o) => (
              <div key={o.id} className="rounded-2xl border border-[#E5E7EB] bg-white p-4 shadow-xs space-y-2">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-bold text-[#0F172A]">
                      Offer #{o.id} · {o.currency || 'AED'} {Number(o.offered_amount || o.amount || 0).toLocaleString()}
                    </p>
                    <p className="text-xs text-[#64748B]">
                      Property #{o.property_id} · Status: <span className="capitalize">{o.status}</span>
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      disabled={busyId === `oa-${o.id}`}
                      onClick={async () => {
                        const data = await runAction(
                          `oa-${o.id}`,
                          () => marketplaceService.analyzeOffer(o.id),
                          'AI Offer analysis ready.'
                        );
                        if (data) setAiPanel({ title: `Deal Intelligence — Offer #${o.id}`, data });
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-2.5 py-1.5 text-[11px] font-semibold text-white disabled:opacity-50"
                    >
                      <Sparkles className="h-3 w-3 text-[#34D399]" /> AI Analyze
                    </button>
                    <button
                      type="button"
                      disabled={busyId === `on-${o.id}`}
                      onClick={async () => {
                        const data = await runAction(
                          `on-${o.id}`,
                          () => marketplaceService.getNegotiationInsights(o.id),
                          'Negotiation insights generated.'
                        );
                        if (data) setAiPanel({ title: `Negotiation Insights — Offer #${o.id}`, data });
                      }}
                      className="rounded-lg border border-[#E5E7EB] px-2.5 py-1.5 text-[11px] font-semibold text-[#0F2442]"
                    >
                      Negotiation AI
                    </button>
                    <button
                      type="button"
                      disabled={busyId === `acc-${o.id}` || o.status === 'accepted'}
                      onClick={() =>
                        runAction(
                          `acc-${o.id}`,
                          () => marketplaceService.acceptOffer(o.id),
                          `Offer #${o.id} accepted.`,
                          offersRes.refetch
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-lg bg-[#059669] px-2.5 py-1.5 text-[11px] font-semibold text-white disabled:opacity-50"
                    >
                      <CheckCircle2 className="h-3 w-3" /> Accept
                    </button>
                    <button
                      type="button"
                      disabled={busyId === `rej-${o.id}` || o.status === 'rejected'}
                      onClick={() =>
                        runAction(
                          `rej-${o.id}`,
                          () => marketplaceService.rejectOffer(o.id),
                          `Offer #${o.id} rejected.`,
                          offersRes.refetch
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] font-semibold text-red-700 disabled:opacity-50"
                    >
                      <XCircle className="h-3 w-3" /> Reject
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        ))}

      {tab === 'viewings' &&
        (viewings.length === 0 ? (
          <EmptyState
            icon={Calendar}
            title="No scheduled viewings"
            description="Property viewing requests awaiting your confirmation will appear here."
          />
        ) : (
          <div className="space-y-3">
            {viewings.map((v) => (
              <div key={v.id} className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#E5E7EB] bg-white p-4 shadow-xs">
                <div>
                  <p className="text-sm font-bold text-[#0F172A]">
                    Viewing #{v.id} · Property #{v.property_id}
                  </p>
                  <p className="text-xs text-[#64748B]">
                    Status: {v.status} · Scheduled: {v.scheduled_start || v.requested_at || 'TBD'}
                  </p>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={busyId === `vc-${v.id}`}
                    onClick={() =>
                      runAction(
                        `vc-${v.id}`,
                        () => marketplaceService.confirmViewing(v.id),
                        `Viewing #${v.id} confirmed.`,
                        viewingsRes.refetch
                      )
                    }
                    className="rounded-lg bg-[#059669] px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    Confirm
                  </button>
                  <button
                    type="button"
                    disabled={busyId === `vr-${v.id}`}
                    onClick={() =>
                      runAction(
                        `vr-${v.id}`,
                        () => marketplaceService.rejectViewing(v.id),
                        `Viewing #${v.id} rejected.`,
                        viewingsRes.refetch
                      )
                    }
                    className="rounded-lg border border-red-200 bg-red-50 px-3 py-1.5 text-xs font-semibold text-red-700"
                  >
                    Reject
                  </button>
                </div>
              </div>
            ))}
          </div>
        ))}

      {tab === 'followups' &&
        (followups.length === 0 ? (
          <EmptyState
            icon={MessageSquare}
            title="No follow-up tasks"
            description="Owner-handled follow-up reminders and AI drafted messages will appear here."
          />
        ) : (
          <div className="space-y-3">
            {followups.map((t) => (
              <div key={t.id} className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#E5E7EB] bg-white p-4 shadow-xs">
                <div>
                  <p className="text-sm font-bold text-[#0F172A]">{t.title || `Follow-up #${t.id}`}</p>
                  <p className="text-xs text-[#64748B]">
                    Status: {t.status} · Due: {t.due_at || '—'}
                  </p>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={busyId === `fs-${t.id}`}
                    onClick={async () => {
                      const data = await runAction(
                        `fs-${t.id}`,
                        () => marketplaceService.suggestFollowupMessage(t.id),
                        'AI message draft generated.'
                      );
                      if (data) setAiPanel({ title: `AI Follow-up Message — Task #${t.id}`, data });
                    }}
                    className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    <Sparkles className="h-3.5 w-3.5 text-[#34D399]" /> Suggest Msg
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      runAction(
                        `fc-${t.id}`,
                        () => marketplaceService.completeFollowup(t.id),
                        `Task #${t.id} completed.`,
                        followupsRes.refetch
                      )
                    }
                    className="rounded-lg bg-[#059669] px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    Complete
                  </button>
                </div>
              </div>
            ))}
          </div>
        ))}
    </div>
  );
}
