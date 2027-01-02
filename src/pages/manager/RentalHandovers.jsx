import { useState } from 'react';
import { CheckCircle2, FileText, KeyRound, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { EmptyState } from '../../components/common/EmptyState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { useAsyncData } from '../../hooks/useAsyncData';
import { handoverService } from '../../services/handoverService';

export function RentalHandovers() {
  const { data, loading, error, refetch } = useAsyncData(
    () => handoverService.listHandovers(),
    []
  );
  const [busyId, setBusyId] = useState(null);
  const [docsByTx, setDocsByTx] = useState({});

  const handovers = data || [];

  const handleAccept = async (ho) => {
    setBusyId(ho.transaction_id);
    try {
      await handoverService.acceptHandover(
        ho.transaction_id,
        'Accepted maintenance handover via Property Manager Portal.'
      );
      toast.success(`Rental handover for ${ho.property_title || `TX #${ho.transaction_id}`} accepted!`);
      refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to accept handover.');
    } finally {
      setBusyId(null);
    }
  };

  const handleViewDocs = async (txId) => {
    try {
      const docs = await handoverService.listSharedDocuments(txId);
      setDocsByTx((prev) => ({ ...prev, [txId]: docs }));
      if (!docs.length) toast.info('No shared transaction documents yet.');
    } catch (err) {
      toast.error(err?.message || 'Documents are available once handover is assigned.');
    }
  };

  if (loading) return <LoadingSkeleton variant="cards" count={2} />;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Rental Handovers"
        subtitle="Phase 8 onboarding handovers from Owners — accept responsibility to activate ongoing maintenance workflows."
      />

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-700">
          {error}
        </div>
      )}

      {handovers.length === 0 ? (
        <EmptyState
          icon={KeyRound}
          title="No rental handovers assigned"
          description="When a Property Owner completes a rental transaction and hands the unit over, it will appear here for acceptance."
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {handovers.map((ho) => {
            const accepted = Boolean(ho.handover_accepted_at) || ho.maintenance_activated;
            const docs = docsByTx[ho.transaction_id];
            return (
              <div
                key={ho.id}
                className="rounded-2xl border border-[#E5E7EB] bg-white p-4 shadow-xs space-y-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-bold text-[#0F172A]">
                      {ho.property_title || `Property #${ho.property_id}`}
                    </p>
                    <p className="text-xs text-[#64748B]">
                      {ho.transaction_ref || `TX #${ho.transaction_id}`} · Onboarding:{' '}
                      {ho.onboarding_status || 'pending'}
                    </p>
                  </div>
                  <span
                    className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold ${
                      accepted
                        ? 'border-emerald-200 bg-emerald-50 text-[#059669]'
                        : 'border-amber-200 bg-amber-50 text-amber-700'
                    }`}
                  >
                    {accepted ? 'Maintenance Active' : ho.handover_status || 'Pending'}
                  </span>
                </div>

                {ho.notes && <p className="text-xs text-[#475569]">{ho.notes}</p>}

                <div className="flex flex-wrap gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => handleViewDocs(ho.transaction_id)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#E5E7EB] px-3 py-1.5 text-xs font-semibold text-[#0F2442] hover:bg-[#F8FAFC]"
                  >
                    <FileText className="h-3.5 w-3.5" /> View Documents
                  </button>
                  {!accepted && (
                    <button
                      type="button"
                      disabled={busyId === ho.transaction_id}
                      onClick={() => handleAccept(ho)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-[#059669] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#047857] disabled:opacity-50"
                    >
                      {busyId === ho.transaction_id ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <CheckCircle2 className="h-3.5 w-3.5" />
                      )}
                      Accept Handover
                    </button>
                  )}
                </div>

                {docs && docs.length > 0 && (
                  <div className="rounded-lg border border-[#E5E7EB] bg-[#F8FAFC] p-2.5 text-xs space-y-1">
                    {docs.map((d) => (
                      <div key={d.id} className="flex items-center justify-between">
                        <span className="truncate font-medium text-[#0F172A]">{d.title || d.filename}</span>
                        <span className="text-[10px] text-[#64748B]">{d.document_type || d.status}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
