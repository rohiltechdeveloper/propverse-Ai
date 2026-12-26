import { ArrowLeft } from 'lucide-react';
import { Link, useParams } from 'react-router-dom';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { ComplaintDetailContent } from '../../components/complaints/ComplaintDetailContent';
import { useAsyncData } from '../../hooks/useAsyncData';
import { complaintService } from '../../services/complaintService';

export function ComplaintDetailPage() {
  const { complaintId } = useParams();
  const { data: complaint, loading, error, refetch } = useAsyncData(
    () => complaintService.getComplaintById(complaintId),
    [complaintId]
  );

  if (loading) {
    return <LoadingSkeleton variant="detail" />;
  }

  if (error || !complaint) {
    return (
      <ErrorState
        title="Complaint record unavailable"
        message={error}
        onRetry={refetch}
      />
    );
  }

  return (
    <div className="space-y-5">
      <div>
        <Link
          to="/owner/complaints"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#64748B] hover:text-[#2563EB]"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Complaints
        </Link>
      </div>
      <ComplaintDetailContent complaint={complaint} onUpdated={refetch} />
    </div>
  );
}
