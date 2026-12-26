import { CheckCircle2, Eye, HelpCircle, XCircle } from 'lucide-react';
import { Link } from 'react-router-dom';
import { APPROVAL_TYPES } from '../../constants/domain';
import { formatCurrency, formatDate } from '../../utils/formatters';
import { StatusBadge } from '../common/StatusBadge';
import { TierBadge } from '../common/TierBadge';

export function ApprovalCard({ approval, onReview, onAction }) {
  const canAct = ['pending', 'more_info_requested'].includes(approval.status);

  return (
    <article className="flex flex-col justify-between rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
      <div className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold text-[#2563EB]">{approval.id}</span>
            <StatusBadge status={approval.status} />
          </div>
          <TierBadge tier={approval.priority} compact />
        </div>

        <div>
          <p className="text-[11px] font-medium uppercase tracking-wide text-[#64748B]">
            {APPROVAL_TYPES[approval.requestType] || approval.requestType}
          </p>
          <h3 className="mt-0.5 text-sm font-semibold text-[#0F172A]">{approval.title}</h3>
        </div>

        <div className="grid grid-cols-2 gap-2 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 text-xs">
          <div>
            <span className="text-[#64748B]">Property</span>
            <p className="truncate font-medium text-[#0F172A]">{approval.propertyName}</p>
          </div>
          <div>
            <span className="text-[#64748B]">Estimated Amount</span>
            <p className="font-semibold text-[#0F172A] tabular-nums">
              {formatCurrency(approval.estimatedAmount)}
            </p>
          </div>
          <div>
            <span className="text-[#64748B]">Complaint</span>
            <p>
              <Link
                to={`/owner/complaints/${approval.relatedComplaintId}`}
                className="font-medium text-[#2563EB] hover:underline"
              >
                {approval.relatedComplaintId}
              </Link>
            </p>
          </div>
          <div>
            <span className="text-[#64748B]">Requested</span>
            <p className="font-medium text-[#0F172A]">{formatDate(approval.requestedAt)}</p>
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 border-t border-[#E2E8F0] pt-3">
        <button
          type="button"
          onClick={() => onReview?.(approval)}
          className="inline-flex items-center gap-1 rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
        >
          <Eye className="h-3.5 w-3.5 text-[#64748B]" />
          Details
        </button>

        {canAct && (
          <>
            <button
              type="button"
              onClick={() => onAction?.(approval, 'more_info_requested')}
              className="inline-flex items-center gap-1 rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
            >
              <HelpCircle className="h-3.5 w-3.5 text-[#64748B]" />
              Info
            </button>
            <button
              type="button"
              onClick={() => onAction?.(approval, 'rejected')}
              className="inline-flex items-center gap-1 rounded-lg border border-red-200 bg-white px-2.5 py-1.5 text-xs font-medium text-[#DC2626] hover:bg-red-50"
            >
              <XCircle className="h-3.5 w-3.5" />
              Reject
            </button>
            <button
              type="button"
              onClick={() => onAction?.(approval, 'approved')}
              className="ml-auto inline-flex items-center gap-1 rounded-lg bg-[#2563EB] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#1D4ED8]"
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              Approve
            </button>
          </>
        )}
      </div>
    </article>
  );
}
