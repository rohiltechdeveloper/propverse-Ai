import { useState } from 'react';
import {
  ArrowLeft,
  CheckCircle2,
  ExternalLink,
  Lock,
  Phone,
  ShieldCheck,
  UserCheck,
} from 'lucide-react';
import { Link, useOutletContext, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { ConfirmationDialog } from '../../components/common/ConfirmationDialog';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { RepairTimeline } from '../../components/repairs/RepairTimeline';
import { useAsyncData } from '../../hooks/useAsyncData';
import { repairService } from '../../services/repairService';
import { formatCurrency, formatDate } from '../../utils/formatters';

export function RepairDetailPage() {
  const { repairId } = useParams();
  const outletCtx = useOutletContext();
  const { data: repair, loading, error, refetch } = useAsyncData(
    () => repairService.getRepairById(repairId),
    [repairId]
  );

  const [verifyDialogOpen, setVerifyDialogOpen] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [zoomImage, setZoomImage] = useState(null);

  const handleConfirmVerification = async (comment) => {
    setVerifying(true);
    try {
      await repairService.acknowledgeVerification(repair.id, comment);
      toast.success(`${repair.id} verified and closed.`);
      setVerifyDialogOpen(false);
      await refetch();
      outletCtx?.refreshShellMetadata?.();
    } catch (err) {
      toast.error(err?.message || 'Unable to verify repair.');
    } finally {
      setVerifying(false);
    }
  };

  if (loading) {
    return <LoadingSkeleton variant="detail" />;
  }

  if (error || !repair) {
    return (
      <ErrorState
        title="Repair job details unavailable"
        message={error}
        onRetry={refetch}
      />
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <Link
          to="/owner/repairs"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#64748B] hover:text-[#2563EB]"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Repairs & Technicians
        </Link>
      </div>

      {/* Header Card */}
      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-bold text-[#2563EB]">{repair.id}</span>
              <TierBadge tier={repair.priority} compact />
              <StatusBadge status={repair.status} />
            </div>
            <h1 className="mt-2 text-xl font-semibold text-[#0F172A]">{repair.title}</h1>
            <p className="mt-1 text-xs text-[#64748B]">
              {repair.propertyName} · Linked Complaint:{' '}
              <Link
                to={`/owner/complaints/${repair.complaintId}`}
                className="font-semibold text-[#2563EB] hover:underline"
              >
                {repair.complaintId}
              </Link>{' '}
              · Started {formatDate(repair.startDate)}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {repair.relatedApproval?.status === 'pending' && (
              <Link
                to={`/owner/approvals?selected=${repair.relatedApproval.id}`}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8]"
              >
                Review Pending Approval ({repair.relatedApproval.id})
                <ExternalLink className="h-3.5 w-3.5" />
              </Link>
            )}

            {repair.status === 'awaiting_verification' && (
              <button
                type="button"
                onClick={() => setVerifyDialogOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#16A34A] px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
              >
                <ShieldCheck className="h-4 w-4" />
                Confirm Verification Sign-Off
              </button>
            )}
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: Description, Checklist, Before/After Photos, Financials */}
        <div className="space-y-6 lg:col-span-7">
          <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
            <h2 className="text-sm font-semibold text-[#0F172A]">
              Repair Scope & Work Progress
            </h2>
            <p className="text-sm leading-relaxed text-[#64748B]">{repair.description}</p>

            <div>
              <div className="flex items-center justify-between text-xs mb-1.5">
                <span className="font-medium text-[#64748B]">Work Progress</span>
                <span className="font-semibold text-[#0F172A]">{repair.progressPercent}%</span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                <div
                  className="h-full rounded-full bg-[#2563EB] transition-all"
                  style={{ width: `${repair.progressPercent}%` }}
                />
              </div>
            </div>

            <div className="space-y-2 pt-1">
              {repair.checklist?.map((item, idx) => (
                <div
                  key={idx}
                  className="flex items-center gap-2.5 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-xs"
                >
                  <CheckCircle2
                    className={`h-4 w-4 shrink-0 ${
                      item.done ? 'text-[#16A34A]' : 'text-[#CBD5E1]'
                    }`}
                  />
                  <span className={item.done ? 'text-[#0F172A]' : 'text-[#64748B]'}>
                    {item.label}
                  </span>
                </div>
              ))}
            </div>
          </section>

          {/* Before & After Evidence */}
          <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
            <h2 className="text-sm font-semibold text-[#0F172A]">
              Before & After Inspection Images
            </h2>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <p className="text-xs font-medium text-[#64748B]">Before Repair</p>
                {repair.beforeImage ? (
                  <button
                    type="button"
                    onClick={() => setZoomImage({ src: repair.beforeImage, label: 'Before Repair Evidence' })}
                    className="w-full overflow-hidden rounded-lg border border-[#E2E8F0] hover:border-[#2563EB]"
                  >
                    <img src={repair.beforeImage} alt="Before repair" className="h-40 w-full object-cover" />
                  </button>
                ) : (
                  <div className="flex h-40 items-center justify-center rounded-lg border border-dashed border-[#E2E8F0] bg-[#F8FAFC] text-xs text-[#64748B]">
                    No pre-repair photo attached
                  </div>
                )}
              </div>

              <div className="space-y-1.5">
                <p className="text-xs font-medium text-[#64748B]">After Repair</p>
                {repair.afterImage ? (
                  <button
                    type="button"
                    onClick={() => setZoomImage({ src: repair.afterImage, label: 'After Repair Evidence' })}
                    className="w-full overflow-hidden rounded-lg border border-[#E2E8F0] hover:border-[#2563EB]"
                  >
                    <img src={repair.afterImage} alt="After repair" className="h-40 w-full object-cover" />
                  </button>
                ) : (
                  <div className="flex h-40 items-center justify-center rounded-lg border border-dashed border-[#E2E8F0] bg-[#F8FAFC] text-xs text-[#64748B]">
                    Uploaded upon technician completion
                  </div>
                )}
              </div>
            </div>
          </section>

          {/* Cost Summary + Completion Guard */}
          <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
            <h2 className="text-sm font-semibold text-[#0F172A]">
              Cost Breakdown & Completion Policy
            </h2>
            <div className="grid grid-cols-2 gap-4">
              <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5">
                <p className="text-xs text-[#64748B]">Estimated Cost</p>
                <p className="mt-1 text-lg font-semibold text-[#0F172A]">
                  {formatCurrency(repair.estimatedCost)}
                </p>
              </div>
              <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5">
                <p className="text-xs text-[#64748B]">Actual Final Cost</p>
                <p className="mt-1 text-lg font-semibold text-[#0F172A]">
                  {repair.actualCost !== null ? formatCurrency(repair.actualCost) : 'Pending completion'}
                </p>
              </div>
            </div>

            {!['completed', 'awaiting_verification', 'verified'].includes(repair.status) && (
              <div className="rounded-lg border border-[#E2E8F0] bg-slate-50 p-3.5 space-y-2">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-[#0F172A]">
                  <Lock className="h-3.5 w-3.5 text-[#64748B]" />
                  Technician Completion Workflow Protected
                </div>
                <p className="text-xs text-[#64748B]">
                  Owners cannot manually mark active field repairs as completed. Job completion must be submitted by the assigned technician with after-repair evidence before verification.
                </p>
                <button
                  type="button"
                  disabled
                  className="cursor-not-allowed rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#94A3B8]"
                >
                  Mark as Completed (Technician App Only)
                </button>
              </div>
            )}
          </section>
        </div>

        {/* Right: Technician & Timeline */}
        <div className="space-y-6 lg:col-span-5">
          <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3">
            <h2 className="text-sm font-semibold text-[#0F172A]">Assigned Technician</h2>
            {repair.technician ? (
              <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-4 space-y-2">
                <div className="flex items-center gap-3">
                  <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-blue-50 text-[#2563EB]">
                    <UserCheck className="h-5 w-5" />
                  </div>
                  <div>
                    <p className="text-sm font-semibold text-[#0F172A]">{repair.technician.name}</p>
                    <p className="text-xs text-[#64748B]">{repair.technician.specialty}</p>
                  </div>
                </div>
                <div className="pt-2 border-t border-[#E2E8F0] text-xs space-y-1 text-[#64748B]">
                  <p>Certification: <strong className="text-[#0F172A]">{repair.technician.certification}</strong></p>
                  <p className="inline-flex items-center gap-1">
                    <Phone className="h-3.5 w-3.5" />
                    Work Contact: <strong className="text-[#0F172A]">{repair.technician.workPhone}</strong>
                  </p>
                </div>
              </div>
            ) : (
              <p className="rounded-lg border border-dashed border-[#E2E8F0] p-4 text-xs text-[#64748B]">
                No technician assigned yet. Pending PROPVERSE Dispatch assignment.
              </p>
            )}
          </section>

          <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[#0F172A]">Repair Timeline</h2>
              <span className="text-xs font-medium text-[#64748B]">
                {repair.verificationStatus}
              </span>
            </div>
            <RepairTimeline currentStatus={repair.status} events={repair.timeline} />
          </section>
        </div>
      </div>

      <ConfirmationDialog
        open={verifyDialogOpen}
        title={`Confirm Verification for ${repair.id}?`}
        description="Confirming verification acknowledges that technician work and after-repair evidence satisfy property standards."
        confirmLabel="Confirm Verification"
        variant="primary"
        commentRequired={false}
        commentLabel="Verification Notes (Optional)"
        loading={verifying}
        onCancel={() => setVerifyDialogOpen(false)}
        onConfirm={handleConfirmVerification}
      />

      {zoomImage && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/70 p-4"
          onClick={() => setZoomImage(null)}
          role="dialog"
          aria-modal="true"
        >
          <div
            className="max-w-xl w-full rounded-xl bg-white p-4 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <img src={zoomImage.src} alt={zoomImage.label} className="w-full rounded-lg" />
            <div className="mt-3 flex items-center justify-between">
              <p className="text-xs font-semibold text-[#0F172A]">{zoomImage.label}</p>
              <button
                type="button"
                onClick={() => setZoomImage(null)}
                className="rounded-lg border border-[#E2E8F0] px-3 py-1 text-xs font-medium text-[#0F172A]"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
