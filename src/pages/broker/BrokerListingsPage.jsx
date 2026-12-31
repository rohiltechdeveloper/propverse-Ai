import { useState } from 'react';
import { Tag } from 'lucide-react';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';

export function BrokerListingsPage() {
  const [tab, setTab] = useState('active');

  return (
    <div className="space-y-5">
      <PageHeader
        title="My Assigned Listings"
        subtitle="Sale and rental listings delegated to you by Property Owners. Respond to invitations here."
      />

      <div className="flex flex-wrap gap-2">
        {[
          ['active', 'Active'],
          ['invited', 'Invitations'],
          ['under_offer', 'Under Offer'],
          ['closed', 'Closed'],
        ].map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setTab(k)}
            className={`rounded-xl border px-3.5 py-1.5 text-xs font-semibold ${
              tab === k
                ? 'border-[#0F2442] bg-[#0F2442] text-white'
                : 'border-[#E5E7EB] bg-white text-[#64748B]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <EmptyState
        icon={Tag}
        title={`No ${tab.replace('_', ' ')} listings yet`}
        description="Assigned sale and rental properties appear here once backend /api/v1/broker-assignments is connected."
      />
    </div>
  );
}
