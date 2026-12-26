import { useState } from 'react';
import {
  AlertTriangle,
  Bot,
  Building2,
  CheckCircle2,
  ExternalLink,
  Lock,
  Phone,
  ShieldAlert,
  UserCheck,
  Wrench,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import { complaintService } from '../../services/complaintService';
import { formatCurrency, formatDateTime } from '../../utils/formatters';
import { StatusBadge } from '../common/StatusBadge';
import { TierBadge } from '../common/TierBadge';
import { RepairTimeline } from '../repairs/RepairTimeline';

export function ComplaintDetailContent({ complaint, onUpdated }) {
  const [selectedAttachment, setSelectedAttachment] = useState(null);
  const [updatingTier, setUpdatingTier] = useState(false);

  if (!complaint) return null;

  const { aiAssessment, tenantSubmission, ownerReview, technician, repair, approval, verificationResult } =
    complaint;

  const isCriticalLocked =
    complaint.tier === 'tier_1' || ownerReview?.canDowngradeCriticalTier === false;

  const handleBlockedDowngradeAttempt = async () => {
    setUpdatingTier(true);
    try {
      await complaintService.requestTierAdjustment(complaint.id, {
        requestedTier: 'tier_2',
        reason: 'Owner manual override check',
      });
      toast.success('Tier updated');
      onUpdated?.();
    } catch (err) {
      toast.error(err?.message || 'Tier downgrade is restricted by safety policy.');
    } finally {
      setUpdatingTier(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Header Metadata */}
      <div className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-bold tracking-wide text-[#2563EB]">{complaint.id}</span>
          <TierBadge tier={complaint.tier} />
          <StatusBadge status={complaint.status} />
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-[#64748B]">
            {complaint.category}
          </span>
        </div>
        <h2 className="mt-2.5 text-lg font-semibold text-[#0F172A] sm:text-xl">
          {complaint.title}
        </h2>
        <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-1.5 text-xs text-[#64748B]">
          <Link
            to={`/owner/properties/${complaint.propertyId}`}
            className="inline-flex items-center gap-1 font-medium text-[#0F172A] hover:text-[#2563EB]"
          >
            <Building2 className="h-3.5 w-3.5 text-[#64748B]" />
            {complaint.propertyName} — Unit {complaint.unitNumber}
          </Link>
          <span>Tenant: <strong className="text-[#0F172A]">{complaint.tenantName}</strong></span>
          <span>Submitted: <strong className="text-[#0F172A]">{formatDateTime(complaint.submittedAt)}</strong></span>
        </div>
      </div>

      {/* Tenant Submission vs PROPVERSE AI Assessment */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* Tenant Complaint Details */}
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
          <div className="flex items-center justify-between border-b border-[#E2E8F0] pb-3">
            <h3 className="text-sm font-semibold text-[#0F172A]">Tenant Submission</h3>
            <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-[#64748B]">
              Tenant Mobile App
            </span>
          </div>
          <p className="text-sm leading-relaxed text-[#0F172A]">
            {tenantSubmission?.description}
          </p>

          <div>
            <p className="text-xs font-semibold text-[#64748B] mb-2">
              Submitted Evidence & Attachments ({tenantSubmission?.attachments?.length || 0})
            </p>
            {tenantSubmission?.attachments?.length > 0 ? (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {tenantSubmission.attachments.map((att) => (
                  <button
                    key={att.id}
                    type="button"
                    onClick={() => setSelectedAttachment(att)}
                    className="group overflow-hidden rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] text-left hover:border-[#2563EB]"
                  >
                    <img
                      src={att.url}
                      alt={att.label}
                      className="h-28 w-full object-cover transition-transform group-hover:scale-[1.02]"
                    />
                    <p className="truncate px-2.5 py-1.5 text-[11px] font-medium text-[#0F172A]">
                      {att.label}
                    </p>
                  </button>
                ))}
              </div>
            ) : (
              <p className="rounded-lg border border-dashed border-[#E2E8F0] px-3 py-4 text-center text-xs text-[#64748B]">
                No photos or attachments uploaded by tenant.
              </p>
            )}
          </div>
        </section>

        {/* AI Assessment — Strictly distinguished from owner decisions */}
        <section className="rounded-xl border border-blue-200 bg-blue-50/35 p-5 shadow-xs space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-blue-200/80 pb-3">
            <div className="flex items-center gap-2">
              <Bot className="h-4 w-4 text-[#2563EB]" />
              <h3 className="text-sm font-semibold text-[#0F172A]">
                PROPVERSE AI Assessment
              </h3>
            </div>
            <span className="rounded bg-blue-100 px-2 py-0.5 text-[11px] font-medium text-[#1D4ED8]">
              AI Backend Assessment
            </span>
          </div>

          <div className="grid grid-cols-2 gap-3 text-xs">
            <div className="rounded-lg border border-blue-100 bg-white p-3">
              <p className="text-[#64748B]">AI Assigned Tier</p>
              <div className="mt-1">
                <TierBadge tier={aiAssessment?.tier || complaint.tier} />
              </div>
            </div>
            <div className="rounded-lg border border-blue-100 bg-white p-3">
              <p className="text-[#64748B]">Severity Classification</p>
              <p className="mt-1 font-semibold text-[#0F172A]">
                {aiAssessment?.severity || '—'}
              </p>
            </div>
          </div>

          <div className="rounded-lg border border-blue-100 bg-white p-3.5 text-xs space-y-2">
            <div>
              <p className="font-semibold text-[#64748B]">Emergency Decision</p>
              <p className="mt-0.5 font-medium text-[#0F172A]">
                {aiAssessment?.emergencyDecision}
              </p>
            </div>
            <div>
              <p className="font-semibold text-[#64748B]">Recommended Action</p>
              <p className="mt-0.5 leading-relaxed text-[#0F172A]">
                {aiAssessment?.recommendedAction}
              </p>
            </div>
          </div>

          {aiAssessment?.safetyInstructions && (
            <div
              role="note"
              className="rounded-lg border border-red-200 bg-[#FEF2F2] p-3.5 text-xs text-red-900"
            >
              <p className="flex items-center gap-1.5 font-semibold text-[#DC2626]">
                <ShieldAlert className="h-4 w-4 shrink-0" />
                Mandatory Safety Instructions
              </p>
              <p className="mt-1 leading-relaxed">{aiAssessment.safetyInstructions}</p>
            </div>
          )}

          <p className="text-[11px] text-[#64748B]">
            Analyzed {formatDateTime(aiAssessment?.analyzedAt)} · Source: {aiAssessment?.source}
          </p>
        </section>
      </div>

      {/* Owner Decision & Safety Guard + Technician & Estimate */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4 lg:col-span-5">
          <div className="flex items-center justify-between border-b border-[#E2E8F0] pb-3">
            <h3 className="text-sm font-semibold text-[#0F172A]">
              Owner Review & Safety Controls
            </h3>
            <span className="text-[11px] font-medium text-[#64748B]">Owner Scope</span>
          </div>

          <div className="space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="text-[#64748B]">Repair Cost Estimate</span>
              <span className="text-sm font-semibold text-[#0F172A]">
                {formatCurrency(complaint.estimatedCost)}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-[#64748B]">Approval Status</span>
              {complaint.approvalStatus ? (
                <StatusBadge status={complaint.approvalStatus} />
              ) : (
                <span className="text-[#64748B]">Not required yet</span>
              )}
            </div>
            {approval && (
              <div className="rounded-lg border border-amber-200 bg-amber-50/70 p-3">
                <p className="font-semibold text-[#0F172A]">
                  Linked Approval: {approval.id}
                </p>
                <p className="mt-0.5 text-[#64748B]">{approval.title}</p>
                <Link
                  to={`/owner/approvals?selected=${approval.id}`}
                  className="mt-2 inline-flex items-center gap-1 font-semibold text-[#2563EB] hover:text-[#1D4ED8]"
                >
                  Review in Approvals <ExternalLink className="h-3 w-3" />
                </Link>
              </div>
            )}
            <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3">
              <p className="font-semibold text-[#64748B]">Owner Decision Summary</p>
              <p className="mt-1 text-[#0F172A]">
                {ownerReview?.ownerDecisionNote || 'No owner decision remarks logged.'}
              </p>
            </div>
          </div>

          {/* Critical Emergency Downgrade Protection */}
          <div className="rounded-lg border border-[#E2E8F0] p-3.5 space-y-2">
            <div className="flex items-center justify-between">
              <p className="text-xs font-semibold text-[#0F172A]">
                Tier Classification Lock
              </p>
              {isCriticalLocked && (
                <span className="inline-flex items-center gap-1 rounded bg-red-50 px-2 py-0.5 text-[11px] font-semibold text-[#DC2626]">
                  <Lock className="h-3 w-3" />
                  Safety Locked
                </span>
              )}
            </div>
            {isCriticalLocked ? (
              <>
                <p className="text-xs leading-relaxed text-[#64748B]">
                  {ownerReview?.downgradeBlockReason ||
                    'Tier 1 Critical Emergencies cannot be manually downgraded without backend safety authorization and inspection clearance.'}
                </p>
                <button
                  type="button"
                  disabled
                  title="Blocked by safety policy for Tier 1 critical complaints"
                  className="inline-flex w-full cursor-not-allowed items-center justify-center gap-1.5 rounded-lg border border-red-200 bg-red-50/60 px-3 py-2 text-xs font-medium text-red-400"
                >
                  <AlertTriangle className="h-3.5 w-3.5" />
                  Manual Downgrade Disabled (Tier 1 Protected)
                </button>
              </>
            ) : (
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs text-[#64748B]">
                  Tier adjustments follow backend permission policy.
                </p>
                <button
                  type="button"
                  disabled={updatingTier}
                  onClick={handleBlockedDowngradeAttempt}
                  className="shrink-0 rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
                >
                  Log Review Note
                </button>
              </div>
            )}
          </div>
        </section>

        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-5 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E2E8F0] pb-3">
            <div className="flex items-center gap-2">
              <Wrench className="h-4 w-4 text-[#2563EB]" />
              <h3 className="text-sm font-semibold text-[#0F172A]">
                Technician, Repair Progress & Verification
              </h3>
            </div>
            {repair && (
              <Link
                to={`/owner/repairs/${repair.id}`}
                className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8]"
              >
                Open Repair {repair.id} <ExternalLink className="h-3 w-3" />
              </Link>
            )}
          </div>

          {technician ? (
            <div className="flex flex-col gap-2 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-50 text-[#2563EB]">
                  <UserCheck className="h-4 w-4" />
                </div>
                <div>
                  <p className="text-xs font-semibold text-[#0F172A]">{technician.name}</p>
                  <p className="text-[11px] text-[#64748B]">
                    {technician.specialty} · {technician.certification}
                  </p>
                </div>
              </div>
              <span className="inline-flex items-center gap-1 text-xs font-medium text-[#0F172A]">
                <Phone className="h-3.5 w-3.5 text-[#64748B]" />
                {technician.workPhone}
              </span>
            </div>
          ) : (
            <div className="rounded-lg border border-dashed border-[#E2E8F0] p-3 text-xs text-[#64748B]">
              No technician assigned yet. Pending dispatch confirmation.
            </div>
          )}

          {repair ? (
            <div>
              <h4 className="mb-3 text-xs font-semibold uppercase tracking-wide text-[#64748B]">
                Repair Timeline
              </h4>
              <RepairTimeline currentStatus={repair.status} events={repair.timeline} />
            </div>
          ) : (
            <p className="text-xs text-[#64748B]">
              No active repair job has been created for this complaint yet.
            </p>
          )}

          <div className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5">
            <div className="flex items-center justify-between">
              <p className="flex items-center gap-1.5 text-xs font-semibold text-[#0F172A]">
                <CheckCircle2 className="h-4 w-4 text-[#16A34A]" />
                Verification Result
              </p>
              <span className="text-xs font-medium text-[#0F172A]">
                {verificationResult?.status || repair?.verificationStatus || 'Pending'}
              </span>
            </div>
            {verificationResult?.notes && (
              <p className="mt-1.5 text-xs text-[#64748B]">{verificationResult.notes}</p>
            )}
          </div>
        </section>
      </div>

      {/* Attachment Lightbox */}
      {selectedAttachment && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/70 p-4"
          onClick={() => setSelectedAttachment(null)}
          role="dialog"
          aria-modal="true"
        >
          <div
            className="max-w-xl w-full rounded-xl bg-white p-4 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <img
              src={selectedAttachment.url}
              alt={selectedAttachment.label}
              className="w-full rounded-lg border border-[#E2E8F0]"
            />
            <div className="mt-3 flex items-center justify-between">
              <p className="text-xs font-semibold text-[#0F172A]">
                {selectedAttachment.label}
              </p>
              <button
                type="button"
                onClick={() => setSelectedAttachment(null)}
                className="rounded-lg border border-[#E2E8F0] px-3 py-1 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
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
