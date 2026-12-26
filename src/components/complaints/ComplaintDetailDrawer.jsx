import { useEffect } from 'react';
import { ExternalLink, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAsyncData } from '../../hooks/useAsyncData';
import { complaintService } from '../../services/complaintService';
import { ErrorState } from '../common/ErrorState';
import { LoadingSkeleton } from '../common/LoadingSkeleton';
import { ComplaintDetailContent } from './ComplaintDetailContent';

export function ComplaintDetailDrawer({ complaintId, onClose, onUpdated }) {
  const { data, loading, error, refetch } = useAsyncData(
    () => (complaintId ? complaintService.getComplaintById(complaintId) : Promise.resolve(null)),
    [complaintId]
  );

  useEffect(() => {
    if (!complaintId) return undefined;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [complaintId, onClose]);

  if (!complaintId) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div
        className="fixed inset-0 bg-slate-900/50 backdrop-blur-[1px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={`Complaint ${complaintId} details`}
        className="relative z-10 flex h-full w-full max-w-3xl flex-col bg-[#F8FAFC] shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4">
          <div className="flex items-center gap-3">
            <h2 className="text-sm font-semibold text-[#0F172A]">
              Complaint Inspection — {complaintId}
            </h2>
            <Link
              to={`/owner/complaints/${complaintId}`}
              onClick={onClose}
              className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] px-2.5 py-1 text-xs font-medium text-[#2563EB] hover:bg-blue-50"
            >
              Full Page <ExternalLink className="h-3 w-3" />
            </Link>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close complaint drawer"
            className="rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100 hover:text-[#0F172A]"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-5">
          {loading ? (
            <LoadingSkeleton variant="detail" />
          ) : error ? (
            <ErrorState message={error} onRetry={refetch} />
          ) : (
            <ComplaintDetailContent
              complaint={data}
              onUpdated={() => {
                refetch();
                onUpdated?.();
              }}
            />
          )}
        </div>
      </aside>
    </div>
  );
}
