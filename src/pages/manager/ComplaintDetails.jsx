import { useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  Bot,
  CheckSquare,
  HardHat,
  Lock,
  MessageSquarePlus,
  ShieldAlert,
} from 'lucide-react';
import { Link, useOutletContext, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { RepairTimeline } from '../../components/manager/repairs/RepairTimeline';
import { COMPLAINT_STATUSES } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerComplaintService } from '../../services/managerComplaintService';
import { managerRepairService } from '../../services/managerRepairService';
import { managerTechnicianService } from '../../services/managerTechnicianService';
import { formatDateTime } from '../../utils/formatters';

export function ComplaintDetails() {
  const { complaintId } = useParams();
  const outletCtx = useOutletContext();
  const { data: complaint, loading, error, refetch } = useAsyncData(
    () => managerComplaintService.getComplaintById(complaintId),
    [complaintId]
  );
  const { data: technicians } = useAsyncData(() => managerTechnicianService.getTechnicians(), []);

  const [noteText, setNoteText] = useState('');
  const [nextStatus, setNextStatus] = useState('');
  const [selectedTechId, setSelectedTechId] = useState('');
  const [busy, setBusy] = useState(false);

  if (loading) return <LoadingSkeleton variant="detail" />;
  if (error || !complaint) return <ErrorState message={error} onRetry={refetch} />;

  const isCriticalLocked = complaint.tier === 'tier_1' || complaint.aiAssessment?.deterministicSafetyFlag;

  const handleAddNote = async (e) => {
    e.preventDefault();
    if (!noteText.trim()) return;
    setBusy(true);
    try {
      await managerComplaintService.addInternalNote(complaint.id, noteText);
      setNoteText('');
      toast.success('Operational note logged');
      await refetch();
    } catch (err) {
      toast.error(err?.message);
    } finally {
      setBusy(false);
    }
  };

  const handleStatusUpdate = async () => {
    if (!nextStatus) return;
    setBusy(true);
    try {
      await managerComplaintService.updateStatus(complaint.id, nextStatus, `Status updated to ${COMPLAINT_STATUSES[nextStatus]?.label || nextStatus}`);
      toast.success('Complaint status updated');
      setNextStatus('');
      await refetch();
      outletCtx?.refreshShellData?.();
    } catch (err) {
      toast.error(err?.message);
    } finally {
      setBusy(false);
    }
  };

  const handleAssignTech = async () => {
    const techId = selectedTechId || complaint.aiAssessment?.recommendedTechnicianId;
    if (!techId || !complaint.repair?.id) {
      toast.error('Select a technician and ensure a repair job exists.');
      return;
    }
    setBusy(true);
    try {
      await managerRepairService.assignTechnician(complaint.repair.id, { technicianId: techId, note: 'Assigned from Complaint Details' });
      toast.success('Technician assigned');
      await refetch();
      outletCtx?.refreshShellData?.();
    } catch (err) {
      toast.error(err?.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <Link to="/manager/complaints" className="inline-flex items-center gap-1.5 text-xs font-medium text-[#64748B] hover:text-[#2563EB]">
        <ArrowLeft className="h-3.5 w-3.5" /> Back to Complaints Inbox
      </Link>

      <div className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-bold text-[#2563EB]">{complaint.id}</span>
          <TierBadge tier={complaint.tier} />
          <StatusBadge status={complaint.status} />
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-[#64748B]">{complaint.category}</span>
        </div>
        <h1 className="text-xl font-semibold text-[#0F172A]">{complaint.title}</h1>
        <p className="text-xs text-[#64748B]">
          {complaint.propertyName} · Unit {complaint.unitNumber} · Tenant: <strong className="text-[#0F172A]">{complaint.tenantName}</strong> · Owner: {complaint.ownerName} · Submitted {formatDateTime(complaint.submittedAt)}
        </p>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* Tenant Complaint Description & Evidence */}
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3">
          <h2 className="text-sm font-semibold text-[#0F172A] border-b border-[#E2E8F0] pb-2">Tenant Complaint Submission</h2>
          <p className="text-sm leading-relaxed text-[#0F172A]">{complaint.description}</p>
          {complaint.images?.length > 0 ? (
            <div className="grid grid-cols-1 gap-2 pt-2">
              {complaint.images.map((img, i) => (
                <img key={i} src={img} alt={`Evidence ${i + 1}`} className="w-full rounded-lg border border-[#E2E8F0]" />
              ))}
            </div>
          ) : (
            <p className="rounded-lg border border-dashed border-[#E2E8F0] p-4 text-center text-xs text-[#64748B]">No images attached by tenant.</p>
          )}
        </section>

        {/* AI Assessment Panel */}
        <section className="rounded-xl border border-blue-200 bg-blue-50/40 p-5 shadow-xs space-y-3">
          <div className="flex items-center justify-between border-b border-blue-200 pb-2">
            <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-[#0F172A]">
              <Bot className="h-4 w-4 text-[#2563EB]" /> AI Complaint Analysis
            </span>
            <span className="rounded bg-blue-100 px-2 py-0.5 text-[10px] font-semibold text-[#1D4ED8]">Live AI / Read-Only</span>
          </div>

          {!complaint.aiAssessment ? (
            <div className="rounded-lg border border-dashed border-blue-200 bg-white p-5 text-center text-xs text-[#64748B]">
              {complaint.aiAssessmentStatus === 'pending'
                ? 'AI analysis pending from backend LangGraph workflow.'
                : 'AI assessment is currently unavailable for this complaint.'}
            </div>
          ) : (
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2">
                <div className="rounded-lg bg-white p-3 border border-blue-100">
                  <p className="text-[#64748B]">Classification</p>
                  <p className="font-semibold text-[#0F172A] mt-0.5">{complaint.aiAssessment.classification}</p>
                </div>
                <div className="rounded-lg bg-white p-3 border border-blue-100">
                  <p className="text-[#64748B]">Severity / Emergency</p>
                  <p className="font-semibold text-[#0F172A] mt-0.5">{complaint.aiAssessment.severity} · {complaint.aiAssessment.isEmergency ? 'YES' : 'NO'}</p>
                </div>
              </div>
              {complaint.aiAssessment.safetyInstructions && (
                <div className="rounded-lg border border-red-200 bg-[#FEF2F2] p-3 text-red-900">
                  <p className="flex items-center gap-1.5 font-semibold text-[#DC2626]"><ShieldAlert className="h-4 w-4" /> Deterministic Safety Instructions</p>
                  <p className="mt-1">{complaint.aiAssessment.safetyInstructions}</p>
                </div>
              )}
              <div className="rounded-lg bg-white p-3 border border-blue-100">
                <p className="font-semibold text-[#64748B]">Recommended Action</p>
                <p className="mt-0.5 text-[#0F172A]">{complaint.aiAssessment.recommendedAction}</p>
              </div>
              {complaint.aiAssessment.recommendedTechnicianName && (
                <div className="rounded-lg bg-white p-3 border border-blue-100">
                  <p className="font-semibold text-[#64748B]">Technician Recommendation</p>
                  <p className="mt-0.5 font-semibold text-[#0F172A]">{complaint.aiAssessment.recommendedTechnicianName}</p>
                  <p className="text-[#64748B]">{complaint.aiAssessment.recommendedRationale}</p>
                </div>
              )}
            </div>
          )}
        </section>
      </div>

      {/* Manager Operational Actions + Timeline */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4 lg:col-span-6">
          <h2 className="text-sm font-semibold text-[#0F172A]">Manager Operational Actions</h2>

          {/* Assign Technician */}
          {complaint.repair && (
            <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5 space-y-2 text-xs">
              <p className="font-semibold text-[#0F172A] flex items-center gap-1.5"><HardHat className="h-4 w-4 text-[#2563EB]" /> Assign Technician ({complaint.repair.id})</p>
              <div className="flex gap-2">
                <select
                  value={selectedTechId || complaint.assignedTechnicianId || complaint.aiAssessment?.recommendedTechnicianId || ''}
                  onChange={(e) => setSelectedTechId(e.target.value)}
                  className="h-9 flex-1 rounded-lg border border-[#E2E8F0] bg-white px-2.5 text-xs"
                >
                  <option value="">Select technician...</option>
                  {(technicians || []).map((t) => (
                    <option key={t.id} value={t.id}>{t.name} — {t.specialty} ({t.availability})</option>
                  ))}
                </select>
                <button type="button" disabled={busy} onClick={handleAssignTech} className="rounded-lg bg-[#2563EB] px-3 py-1.5 text-xs font-semibold text-white">Assign</button>
              </div>
            </div>
          )}

          {/* Status Update */}
          <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5 space-y-2 text-xs">
            <p className="font-semibold text-[#0F172A]">Update Allowed Complaint Status</p>
            <div className="flex gap-2">
              <select value={nextStatus} onChange={(e) => setNextStatus(e.target.value)} className="h-9 flex-1 rounded-lg border border-[#E2E8F0] bg-white px-2.5 text-xs">
                <option value="">Select next status...</option>
                {Object.values(COMPLAINT_STATUSES).map((s) => (
                  <option key={s.key} value={s.key}>{s.label}</option>
                ))}
              </select>
              <button type="button" disabled={busy || !nextStatus} onClick={handleStatusUpdate} className="rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5 font-semibold hover:bg-slate-50 disabled:opacity-50">Update</button>
            </div>
            <div className="flex flex-wrap gap-2 pt-1">
              <Link to={`/manager/approvals?complaintId=${complaint.id}&propertyId=${complaint.propertyId}`} className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1.5 font-medium text-[#2563EB] hover:bg-blue-50">
                <CheckSquare className="h-3.5 w-3.5" /> Request Owner Approval
              </Link>
              <button
                type="button"
                disabled={busy}
                onClick={async () => {
                  await managerComplaintService.updateStatus(complaint.id, 'escalated', 'Escalated to owner attention');
                  toast.warning('Escalated to Property Owner');
                  refetch();
                }}
                className="inline-flex items-center gap-1 rounded-md border border-red-200 bg-white px-2.5 py-1.5 font-medium text-[#DC2626] hover:bg-red-50"
              >
                <AlertTriangle className="h-3.5 w-3.5" /> Escalate
              </button>
            </div>
          </div>

          {isCriticalLocked && (
            <div className="rounded-lg border border-red-200 bg-red-50/60 p-3 text-xs text-red-900 space-y-1.5">
              <p className="inline-flex items-center gap-1 font-semibold"><Lock className="h-3.5 w-3.5" /> Tier 1 Safety Rule Locked</p>
              <p className="text-[#64748B]">Managers cannot downgrade Tier 1 critical incidents flagged by deterministic backend safety rules.</p>
              <button type="button" disabled className="cursor-not-allowed rounded border border-red-200 bg-white px-2.5 py-1 text-[11px] text-red-300">Downgrade Tier Disabled</button>
            </div>
          )}

          {/* Internal Operational Notes */}
          <form onSubmit={handleAddNote} className="space-y-2 text-xs">
            <label className="font-semibold text-[#0F172A] flex items-center gap-1.5">
              <MessageSquarePlus className="h-4 w-4 text-[#64748B]" /> Internal Operational Notes
            </label>
            <textarea rows={2} value={noteText} onChange={(e) => setNoteText(e.target.value)} placeholder="Log operational updates, vendor callouts, or tenant access notes..." className="w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
            <button type="submit" disabled={busy || !noteText.trim()} className="rounded-lg bg-[#0F172A] px-3 py-1.5 font-medium text-white disabled:opacity-50">Add Note</button>
            <div className="space-y-2 pt-2">
              {(complaint.managerDecision?.notes || []).map((n) => (
                <div key={n.id} className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-2.5">
                  <p className="text-[#0F172A]">{n.text}</p>
                  <p className="mt-1 text-[10px] text-[#64748B]">{n.author} · {formatDateTime(n.timestamp)}</p>
                </div>
              ))}
            </div>
          </form>
        </section>

        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4 lg:col-span-6">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[#0F172A]">Repair Timeline & Verification</h2>
            {complaint.repair && (
              <Link to={`/manager/repairs/${complaint.repair.id}`} className="text-xs font-semibold text-[#2563EB] hover:underline">
                Open {complaint.repair.id}
              </Link>
            )}
          </div>
          {complaint.repair ? (
            <RepairTimeline currentStatus={complaint.repair.status} events={complaint.repair.timeline} />
          ) : (
            <p className="text-xs text-[#64748B]">No repair job linked yet.</p>
          )}
        </section>
      </div>
    </div>
  );
}
