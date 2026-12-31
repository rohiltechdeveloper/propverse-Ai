import { useState } from 'react';
import { MessageSquare } from 'lucide-react';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';

export function BrokerEnquiriesPage() {
  const [status, setStatus] = useState('new');

  return (
    <div className="space-y-5">
      <PageHeader
        title="Enquiries & Viewings"
        subtitle="Respond to buyer and tenant enquiries and coordinate property visits."
      />

      <div className="flex flex-wrap gap-2">
        {[
          ['new', 'New'],
          ['contacted', 'Contacted'],
          ['scheduled', 'Viewing Scheduled'],
          ['closed', 'Closed'],
        ].map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setStatus(k)}
            className={`rounded-xl border px-3.5 py-1.5 text-xs font-semibold ${
              status === k
                ? 'border-[#0F2442] bg-[#0F2442] text-white'
                : 'border-[#E5E7EB] bg-white text-[#64748B]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <EmptyState
        icon={MessageSquare}
        title={`No ${status} enquiries`}
        description="Incoming enquiries from the User (Buyer/Tenant) marketplace app will appear here in real time."
      />
    </div>
  );
}
