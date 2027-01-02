import { useEffect, useState } from 'react';
import { FileText, Handshake, Loader2, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { AiResultCard } from '../../components/common/AiResultCard';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';
import { brokerService } from '../../services/brokerService';

export function BrokerDealsPage() {
  const [offers, setOffers] = useState([]);
  const [txs, setTxs] = useState([]);
  const [selectedTxId, setSelectedTxId] = useState(null);
  const [txDetail, setTxDetail] = useState(null);
  const [loadingTx, setLoadingTx] = useState(false);
  const [aiOut, setAiOut] = useState(null);
  const [agreementTitle, setAgreementTitle] = useState('');

  useEffect(() => {
    Promise.all([
      brokerService.listOffers().catch(() => []),
      brokerService.listTransactions().catch(() => []),
    ]).then(([o, t]) => {
      setOffers(o);
      setTxs(t);
    });
  }, []);

  const openTx = async (txId) => {
    setSelectedTxId(txId);
    setLoadingTx(true);
    try {
      const [tx, docs, agreements, payments, reminders] = await Promise.all([
        brokerService.getTransaction(txId),
        brokerService.listTxDocuments(txId).catch(() => []),
        brokerService.listTxAgreements(txId).catch(() => []),
        brokerService.listTxPayments(txId).catch(() => []),
        brokerService.listPaymentReminders(txId).catch(() => []),
      ]);
      setTxDetail({ tx, docs, agreements, payments, reminders });
    } catch (err) {
      toast.error(err?.message || 'Unable to load transaction workspace.');
    } finally {
      setLoadingTx(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Offers, Deal Intelligence & Transactions"
        subtitle="Phase 7 AI offer analysis & negotiation suggestions + Phase 8 shared transaction coordination."
      />

      {aiOut && <AiResultCard title={aiOut.title} data={aiOut.data} onClose={() => setAiOut(null)} />}

      <section className="space-y-3">
        <h2 className="text-sm font-bold text-[#0F172A]">Offers ({offers.length})</h2>
        {offers.length === 0 ? (
          <EmptyState icon={Handshake} title="No offers yet" description="Offers on your assigned properties appear here." />
        ) : (
          offers.map((o) => (
            <div key={o.id} className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[#E5E7EB] bg-white p-4">
              <div>
                <p className="text-sm font-bold text-[#0F172A]">
                  Offer #{o.id} · {o.currency || 'AED'} {Number(o.offered_amount || o.amount || 0).toLocaleString()}
                </p>
                <p className="text-xs text-[#64748B]">Property #{o.property_id} · Status: {o.status}</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      const data = await brokerService.analyzeOffer(o.id);
                      setAiOut({ title: `Deal Intelligence — Offer #${o.id}`, data });
                    } catch (err) {
                      toast.error(err?.message || 'Deal AI unavailable.');
                    }
                  }}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-3 py-1.5 text-xs font-semibold text-white"
                >
                  <Sparkles className="h-3.5 w-3.5 text-[#34D399]" /> AI Analyze
                </button>
                <button
                  type="button"
                  onClick={async () => {
                    try {
                      const data = await brokerService.getNegotiationInsights(o.id);
                      setAiOut({ title: `Negotiation Insights — Offer #${o.id}`, data });
                    } catch (err) {
                      toast.error(err?.message || 'Negotiation AI unavailable.');
                    }
                  }}
                  className="rounded-lg border border-[#E5E7EB] px-3 py-1.5 text-xs font-semibold text-[#0F2442]"
                >
                  Negotiation AI
                </button>
              </div>
            </div>
          ))
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-bold text-[#0F172A]">Shared Transactions ({txs.length})</h2>
        {txs.length === 0 ? (
          <div className="rounded-2xl border border-[#E5E7EB] bg-white p-4 text-xs text-[#64748B]">
            No shared transactions yet. Accepted offers automatically create a transaction workspace.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
            <div className="space-y-2 lg:col-span-1">
              {txs.map((tx) => (
                <button
                  key={tx.id}
                  type="button"
                  onClick={() => openTx(tx.id)}
                  className={`w-full rounded-xl border p-3.5 text-left transition ${
                    selectedTxId === tx.id
                      ? 'border-[#059669] bg-emerald-50/60'
                      : 'border-[#E5E7EB] bg-white hover:border-[#0F2442]/30'
                  }`}
                >
                  <p className="text-xs font-bold text-[#0F2442]">{tx.transaction_ref || `TX #${tx.id}`}</p>
                  <p className="text-[11px] text-[#64748B]">{tx.transaction_type} · {tx.current_stage || tx.status}</p>
                </button>
              ))}
            </div>

            <div className="lg:col-span-2">
              {loadingTx ? (
                <div className="flex justify-center rounded-2xl border border-[#E5E7EB] bg-white p-8">
                  <Loader2 className="h-5 w-5 animate-spin text-[#0F2442]" />
                </div>
              ) : !txDetail ? (
                <div className="rounded-2xl border border-[#E5E7EB] bg-white p-8 text-center text-xs text-[#64748B]">
                  Select a transaction to view documents, prepare agreements, and track payment schedules.
                </div>
              ) : (
                <div className="rounded-2xl border border-[#E5E7EB] bg-white p-5 space-y-4 text-xs">
                  <div>
                    <h3 className="text-base font-bold text-[#0F2442]">
                      {txDetail.tx.transaction_ref || `Transaction #${txDetail.tx.id}`}
                    </h3>
                    <p className="text-[#64748B]">
                      {txDetail.tx.transaction_type} · Stage: {txDetail.tx.current_stage || txDetail.tx.status}
                    </p>
                  </div>

                  <div className="space-y-2">
                    <p className="font-bold uppercase text-[#0F2442]">Documents ({txDetail.docs.length})</p>
                    {txDetail.docs.length === 0 ? (
                      <p className="text-[#64748B]">No documents uploaded yet.</p>
                    ) : (
                      txDetail.docs.map((d) => (
                        <div key={d.id} className="flex items-center justify-between rounded-lg border border-[#E5E7EB] px-3 py-2">
                          <span className="flex items-center gap-1.5 font-medium"><FileText className="h-3.5 w-3.5 text-[#059669]" /> {d.title || d.filename}</span>
                          <span className="text-[10px] text-[#64748B]">{d.category || d.status}</span>
                        </div>
                      ))
                    )}
                  </div>

                  <div className="space-y-2">
                    <p className="font-bold uppercase text-[#0F2442]">Agreements ({txDetail.agreements.length})</p>
                    <form
                      onSubmit={async (e) => {
                        e.preventDefault();
                        if (!agreementTitle.trim()) return;
                        try {
                          await brokerService.createAgreement(txDetail.tx.id, {
                            title: agreementTitle.trim(),
                            agreement_type: txDetail.tx.transaction_type === 'RENT' ? 'rental_agreement' : 'sale_agreement',
                          });
                          toast.success('Agreement draft prepared for Owner approval.');
                          setAgreementTitle('');
                          openTx(txDetail.tx.id);
                        } catch (err) {
                          toast.error(err?.message || 'Unable to prepare agreement.');
                        }
                      }}
                      className="flex gap-2"
                    >
                      <input
                        placeholder="Prepare agreement draft title..."
                        value={agreementTitle}
                        onChange={(e) => setAgreementTitle(e.target.value)}
                        className="h-8 flex-1 rounded-lg border border-[#E2E8F0] px-2.5 text-xs"
                      />
                      <button type="submit" className="rounded-lg bg-[#0F2442] px-3 text-xs font-semibold text-white">
                        Prepare
                      </button>
                    </form>
                    {txDetail.agreements.map((ag) => (
                      <div key={ag.id} className="rounded-lg border border-[#E5E7EB] px-3 py-2 flex justify-between">
                        <span>{ag.title}</span>
                        <span className="font-semibold text-[#059669]">{ag.status}</span>
                      </div>
                    ))}
                  </div>

                  <div className="space-y-2">
                    <p className="font-bold uppercase text-[#0F2442]">Payments ({txDetail.payments.length}) · Reminders ({txDetail.reminders.length})</p>
                    {txDetail.payments.length === 0 ? (
                      <p className="text-[#64748B]">No payment milestones configured yet.</p>
                    ) : (
                      txDetail.payments.map((p) => (
                        <div key={p.id} className="rounded-lg border border-[#E5E7EB] px-3 py-2 flex justify-between">
                          <span>{p.milestone_type || 'Payment'} — {Number(p.amount_due || p.amount || 0).toLocaleString()}</span>
                          <span className="font-semibold">{p.status}</span>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
