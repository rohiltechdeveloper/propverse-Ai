import { useState } from 'react';
import { ArrowLeft, CheckSquare, ShieldCheck, XCircle } from 'lucide-react';
import { Link, useOutletContext, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { ConfirmationDialog } from '../../components/common/ConfirmationDialog';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { RepairTimeline } from '../../components/manager/repairs/RepairTimeline';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerRepairService } from '../../services/managerRepairService';
import { managerTechnicianService } from '../../services/managerTechnicianService';
import { formatCurrency, formatDate, formatDateTime } from '../../utils/formatters';

export function RepairDetails() {
  const { repairId } = useParams();
  const outletCtx = useOutletContext();
  const { data: repair, loading, error, refetch } = useAsyncData(() => managerRepairService.getRepairById(repairId), [repairId]);
  const { data: technicians } = useAsyncData(() => managerTechnicianService.getTechnicians(), []);

  const [selectedTechId, setSelectedTechId] = useState('');
  const [verifyAction, setVerifyAction] = useState(null); // { approved: bool }
  const [busy, setBusy] = useState(false);

  if (loading) return <LoadingSkeleton variant="detail" />;
  if (error || !repair) return <ErrorState message={error} onRetry={refetch} />;

  const handleAssign = async () => {
    const tid = selectedTechId || repair.assignedTechnicianId;
    if (!tid) return;
    setBusy(true);
    try {
      await managerRepairService.assignTechnician(repair.id, { technicianId: tid, note: 'Manager assignment update' });
      toast.success('Technician assignment updated');
      await refetch();
      outletCtx?.refreshShellData?.();
    } catch (err) {
      toast.error(err?.message);
    } finally {
      setBusy(false);
    }
  };

  const handleVerifyConfirm = async (notes) => {
    if (!verifyAction) return;
    setBusy(true);
    try {
      await managerRepairService.verifyRepair(repair.id, { approved: verifyAction.approved, notes });
      toast.success(verifyAction.approved ? 'Repair verified' : 'Rework requested');
      setVerifyAction(null);
      await refetch();
      outletCtx?.refreshShellData?.();
    } catch (err) {
      toast.error(err?.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <Link to="/manager/repairs" className="inline-flex items-center gap-1.5 text-xs font-medium text-[#64748B] hover:text-[#2563EB]">
        <ArrowLeft className="h-3.5 w-3.5" /> Back to Repair Tracking
      </Link>

      <div className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs flex flex-col sm:flex-row sm:items-start sm:justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-bold text-[#2563EB]">{repair.id}</span>
            <TierBadge tier={repair.priority} compact />
            <StatusBadge status={repair.status} />
          </div>
          <h1 className="mt-2 text-xl font-semibold text-[#0F172A]">{repair.description}</h1>
          <p className="mt-1 text-xs text-[#64748B]">
            {repair.propertyName} · Unit {repair.unitNumber} · Complaint:{' '}
            <Link to={`/manager/complaints/${repair.complaintId}`} className="font-semibold text-[#2563EB] hover:underline">{repair.complaintId}</Link>{' '}
            · Started {formatDate(repair.startDate)}
          </p>
        </div>

        <div className="flex flex-wrap gap-2 shrink-0">
          <Link to={`/manager/approvals?complaintId=${repair.complaintId}&propertyId=${repair.propertyId}&repairId=${repair.id}`} className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3 py-2 text-xs font-semibold hover:bg-slate-50">
            <CheckSquare className="h-3.5 w-3.5 text-[#2563EB]" /> Submit Owner Approval
          </Link>
          {repair.status === 'awaiting_verification' && (
            <>
              <button type="button" onClick={() => setVerifyAction({ approved: false })} className="inline-flex items-center gap-1 rounded-lg border border-red-200 bg-white px-3 py-2 text-xs font-semibold text-[#DC2626] hover:bg-red-50">
                <XCircle className="h-3.5 w-3.5" /> Request Rework
              </button>
              <button type="button" onClick={() => setVerifyAction({ approved: true })} className="inline-flex items-center gap-1 rounded-lg bg-[#16A34A] px-3 py-2 text-xs font-semibold text-white hover:bg-emerald-700">
                <ShieldCheck className="h-3.5 w-3.5" /> Verify Repair
              </button>
            </>
          )}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="space-y-6 lg:col-span-7">
          <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3 text-xs">
            <h2 className="text-sm font-semibold text-[#0F172A]">Evidence (Before & After)</h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <p className="mb-1 text-[#64748B]">Before Repair</p>
                {repair.beforeImage ? <img src={repair.beforeImage} alt="Before" className="w-full rounded-lg border border-[#E2E8F0]" /> : <div className="flex h-36 items-center justify-center rounded-lg border border-dashed border-[#E2E8F0] bg-[#F8FAFC] text-[#64748B]">No before photo</div>}
              </div>
              <div>
                <p className="mb-1 text-[#64748B]">After Repair</p>
                {repair.afterImage ? <img src={repair.afterImage} alt="After" className="w-full rounded-lg border border-[#E2E8F0]" /> : <div className="flex h-36 items-center justify-center rounded-lg border border-dashed border-[#E2E8F0] bg-[#F8FAFC] text-[#64748B]">Pending technician upload</div>}
              </div>
            </div>
            <p className="pt-2"><strong>Technician Notes:</strong> {repair.technicianNotes || 'None logged yet.'}</p>
            <div className="grid grid-cols-2 gap-3 pt-1">
              <div className="rounded-lg bg-[#F8FAFC] p-3 border border-[#E2E8F0]">
                <p className="text-[#64748B]">Estimated Maintenance Amount</p>
                <p className="mt-0.5 text-sm font-semibold text-[#0F172A]">{formatCurrency(repair.estimatedCost)}</p>
              </div>
              <div className="rounded-lg bg-[#F8FAFC] p-3 border border-[#E2E8F0]">
                <p className="text-[#64748B]">Actual Amount (If Provided)</p>
                <p className="mt-0.5 text-sm font-semibold text-[#0F172A]">{repair.actualCost !== null ? formatCurrency(repair.actualCost) : '—'}</p>
              </div>
            </div>
          </section>

          {repair.reworkHistory?.length > 0 && (
            <section className="rounded-xl border border-amber-200 bg-amber-50/50 p-5 space-y-2 text-xs">
              <h2 className="text-sm font-semibold text-[#0F172A]">Rework History</h2>
              {repair.reworkHistory.map((rw, idx) => (
                <div key={idx} className="rounded-lg bg-white border border-amber-200 p-3">
                  <p className="font-medium text-[#0F172A]">{rw.reason}</p>
                  <p className="text-[11px] text-[#64748B] mt-0.5">{rw.requestedBy} · {formatDateTime(rw.timestamp)}</p>
                </div>
              ))}
            </section>
          )}
        </div>

        <div className="space-y-6 lg:col-span-5">
          <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3 text-xs">
            <h2 className="text-sm font-semibold text-[#0F172A]">Technician Assignment</h2>
            <p className="text-[#64748B]">Current: <strong className="text-[#0F172A]">{repair.technicianName || 'Unassigned'}</strong></p>
            <div className="flex gap-2">
              <select value={selectedTechId || repair.assignedTechnicianId || ''} onChange={(e) => setSelectedTechId(e.target.value)} className="h-9 flex-1 rounded-lg border border-[#E2E8F0] bg-white px-2.5 text-xs">
                <option value="">Select technician...</option>
                {(technicians || []).map((t) => <option key={t.id} value={t.id}>{t.name} ({t.specialty})</option>)}
              </select>
              <button type="button" disabled={busy} onClick={handleAssign} className="rounded-lg bg-[#2563EB] px-3 py-1.5 font-semibold text-white">Save</button>
            </div>
          </section>

          <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3">
            <h2 className="text-sm font-semibold text-[#0F172A]">Repair Timeline</h2>
            <RepairTimeline currentStatus={repair.status} events={repair.timeline} />
          </section>
        </div>
      </div>

      <ConfirmationDialog
        open={Boolean(verifyAction)}
        title={verifyAction?.approved ? `Verify Repair ${repair.id}?` : `Request Rework on ${repair.id}?`}
        description={verifyAction?.approved ? 'Marks this job as verified through the authorized verification workflow.' : 'Returns the job to In Progress for technician rework.'}
        confirmLabel={verifyAction?.approved ? 'Confirm Verification' : 'Send Rework Request'}
        variant={verifyAction?.approved ? 'primary' : 'danger'}
        commentRequired={!verifyAction?.approved}
        commentLabel={verifyAction?.approved ? 'Verification Notes (Optional)' : 'Rework Reason (Required)'}
        loading={busy}
        onCancel={() => setVerifyAction(null)}
        onConfirm={handleVerifyConfirm}
      />
    </div>
  );
}
