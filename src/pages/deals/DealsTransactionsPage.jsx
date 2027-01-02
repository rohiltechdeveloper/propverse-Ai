import { useState } from 'react';
import { CheckCircle2, FileCheck2, Handshake, Landmark, Loader2, ShieldCheck } from 'lucide-react';
import { toast } from 'sonner';
import { EmptyState } from '../../components/common/EmptyState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { useAsyncData } from '../../hooks/useAsyncData';
import { marketplaceService } from '../../services/marketplaceService';

export function DealsTransactionsPage() {
  const txRes = useAsyncData(() => marketplaceService.listTransactions().catch(() => []), []);
  const upiRes = useAsyncData(() => marketplaceService.getUpiConfig().catch(() => null), []);
  const [selectedTxId, setSelectedTxId] = useState(null);
  const [details, setDetails] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [vpa, setVpa] = useState('');
  const [payeeName, setPayeeName] = useState('');
  const [utrInputs, setUtrInputs] = useState({});

  const transactions = txRes.data || [];

  const openTransaction = async (txId) => {
    setSelectedTxId(txId);
    setLoadingDetail(true);
    try {
      const [tx, payments, agreements] = await Promise.all([
        marketplaceService.getTransaction(txId),
        marketplaceService.listTransactionPayments(txId).catch(() => []),
        marketplaceService.listTransactionAgreements(txId).catch(() => []),
      ]);
      setDetails({ tx, payments, agreements });
    } catch (err) {
      toast.error(err?.message || 'Unable to load transaction details.');
    } finally {
      setLoadingDetail(false);
    }
  };

  const handleSaveUpi = async (e) => {
    e.preventDefault();
    try {
      await marketplaceService.saveUpiConfig({
        upi_vpa: vpa.trim(),
        payee_display_name: payeeName.trim(),
      });
      toast.success('Direct UPI config saved.');
      upiRes.refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to save UPI configuration.');
    }
  };

  const handleConfirmPayment = async (payment) => {
    const utr = (utrInputs[payment.id] || '').trim();
    if (!utr) {
      toast.error('Please enter the bank UTR / reference number.');
      return;
    }
    try {
      await marketplaceService.confirmPayment(payment.id, {
        amount_received: Number(payment.amount_due || payment.amount || 0),
        utr_number: utr,
      });
      toast.success(`Payment #${payment.id} confirmed.`);
      openTransaction(selectedTxId);
    } catch (err) {
      toast.error(err?.message || 'Unable to confirm payment.');
    }
  };

  if (txRes.loading) return <LoadingSkeleton variant="cards" count={2} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Deals & Transactions"
        subtitle="Phase 8 shared transaction workspaces — agreements, direct UPI/UTR confirmation, rental handovers, and safe closure."
      />

      <div className="rounded-2xl border border-[#E5E7EB] bg-white p-4 shadow-xs space-y-3">
        <p className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-[#0F2442]">
          <Landmark className="h-4 w-4 text-[#059669]" /> Direct UPI Receiving Configuration
        </p>
        {upiRes.data?.upi_vpa && (
          <p className="text-xs text-[#059669] font-medium">
            Active: {upiRes.data.payee_display_name} ({upiRes.data.upi_vpa})
          </p>
        )}
        <form onSubmit={handleSaveUpi} className="flex flex-wrap gap-2">
          <input
            value={vpa}
            onChange={(e) => setVpa(e.target.value)}
            placeholder="owner@bank (UPI VPA)"
            className="h-9 flex-1 min-w-[180px] rounded-lg border border-[#E2E8F0] px-3 text-xs"
          />
          <input
            value={payeeName}
            onChange={(e) => setPayeeName(e.target.value)}
            placeholder="Payee Display Name"
            className="h-9 flex-1 min-w-[180px] rounded-lg border border-[#E2E8F0] px-3 text-xs"
          />
          <button
            type="submit"
            className="rounded-lg bg-[#0F2442] px-4 py-2 text-xs font-semibold text-white"
          >
            Save UPI
          </button>
        </form>
      </div>

      {transactions.length === 0 ? (
        <EmptyState
          icon={Handshake}
          title="No active transactions"
          description="Accepted offers create shared Sale or Rental transaction workspaces with LangGraph stage tracking."
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div className="space-y-2 lg:col-span-1">
            {transactions.map((tx) => (
              <button
                key={tx.id}
                type="button"
                onClick={() => openTransaction(tx.id)}
                className={`w-full rounded-xl border p-3.5 text-left transition ${
                  selectedTxId === tx.id
                    ? 'border-[#059669] bg-emerald-50/60'
                    : 'border-[#E5E7EB] bg-white hover:border-[#0F2442]/30'
                }`}
              >
                <p className="text-xs font-bold text-[#0F2442]">{tx.transaction_ref || `TX #${tx.id}`}</p>
                <p className="mt-0.5 text-[11px] text-[#64748B]">
                  {tx.transaction_type} · Stage: {tx.current_stage || tx.status}
                </p>
              </button>
            ))}
          </div>

          <div className="lg:col-span-2">
            {loadingDetail ? (
              <div className="flex items-center justify-center rounded-2xl border border-[#E5E7EB] bg-white p-10">
                <Loader2 className="h-6 w-6 animate-spin text-[#0F2442]" />
              </div>
            ) : !details ? (
              <div className="rounded-2xl border border-[#E5E7EB] bg-white p-8 text-center text-xs text-[#64748B]">
                Select a transaction on the left to manage agreements, payments, handover, and closure.
              </div>
            ) : (
              <div className="rounded-2xl border border-[#E5E7EB] bg-white p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-base font-bold text-[#0F2442]">
                      {details.tx.transaction_ref || `Transaction #${details.tx.id}`}
                    </h2>
                    <p className="text-xs text-[#64748B]">
                      {details.tx.transaction_type} · Property #{details.tx.property_id} · Status: {details.tx.status}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          await marketplaceService.confirmTransaction(details.tx.id);
                          toast.success('Transaction confirmed.');
                          openTransaction(details.tx.id);
                        } catch (err) {
                          toast.error(err?.message || 'Unable to confirm.');
                        }
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-[#059669] px-3 py-1.5 text-xs font-semibold text-white"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" /> Confirm
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          await marketplaceService.closeTransaction(details.tx.id);
                          toast.success('Transaction closed.');
                          openTransaction(details.tx.id);
                          txRes.refetch();
                        } catch (err) {
                          toast.error(err?.message || 'Unable to close transaction yet.');
                        }
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-3 py-1.5 text-xs font-semibold text-white"
                    >
                      <ShieldCheck className="h-3.5 w-3.5" /> Close TX
                    </button>
                  </div>
                </div>

                {details.agreements.length > 0 && (
                  <div className="space-y-2">
                    <h3 className="flex items-center gap-1.5 text-xs font-bold uppercase text-[#0F2442]">
                      <FileCheck2 className="h-3.5 w-3.5 text-[#059669]" /> Agreements
                    </h3>
                    {details.agreements.map((ag) => (
                      <div key={ag.id} className="flex items-center justify-between rounded-lg border border-[#E5E7EB] p-2.5 text-xs">
                        <span>{ag.title || `Agreement v${ag.version_number || ag.id}`} · {ag.status}</span>
                        <button
                          type="button"
                          onClick={async () => {
                            try {
                              await marketplaceService.approveAgreement(ag.id);
                              toast.success('Agreement approved.');
                              openTransaction(details.tx.id);
                            } catch (err) {
                              toast.error(err?.message || 'Unable to approve agreement.');
                            }
                          }}
                          className="rounded-md bg-[#059669] px-2.5 py-1 text-[11px] font-semibold text-white"
                        >
                          Approve
                        </button>
                      </div>
                    ))}
                  </div>
                )}

                {details.payments.length > 0 && (
                  <div className="space-y-2">
                    <h3 className="text-xs font-bold uppercase text-[#0F2442]">Payments & UTR Confirmation</h3>
                    {details.payments.map((pay) => (
                      <div key={pay.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#E5E7EB] p-2.5 text-xs">
                        <div>
                          <p className="font-semibold text-[#0F172A]">
                            {pay.milestone_type || 'Payment'} — {Number(pay.amount_due || pay.amount || 0).toLocaleString()}
                          </p>
                          <p className="text-[#64748B]">Status: {pay.status}</p>
                        </div>
                        {pay.status !== 'PAID' && pay.status !== 'CANCELLED' && (
                          <div className="flex items-center gap-1.5">
                            <input
                              placeholder="UTR #"
                              value={utrInputs[pay.id] || ''}
                              onChange={(e) => setUtrInputs((p) => ({ ...p, [pay.id]: e.target.value }))}
                              className="h-7 w-28 rounded border border-[#E2E8F0] px-2 text-[11px]"
                            />
                            <button
                              type="button"
                              onClick={() => handleConfirmPayment(pay)}
                              className="rounded-md bg-[#059669] px-2.5 py-1 text-[11px] font-semibold text-white"
                            >
                              Confirm Paid
                            </button>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
