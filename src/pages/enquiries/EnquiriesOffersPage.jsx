import { useState } from 'react';
import { Handshake } from 'lucide-react';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';

export function EnquiriesOffersPage() {
  const [tab, setTab] = useState('enquiries');

  return (
    <div className="space-y-5">
      <PageHeader
        title="Enquiries & Offers"
        subtitle="Review buyer and tenant enquiries, schedule viewings, and accept, counter, or reject property offers."
      />

      <div className="inline-flex rounded-xl border border-[#E5E7EB] bg-white p-1">
        {[
          ['enquiries', 'Enquiries'],
          ['offers', 'Offers'],
          ['deals', 'Deals'],
        ].map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setTab(k)}
            className={`rounded-lg px-4 py-1.5 text-xs font-semibold transition-colors ${
              tab === k ? 'bg-[#0F2442] text-white' : 'text-[#64748B]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <EmptyState
        icon={Handshake}
        title={`No ${tab} yet — API pending`}
        description="Once backend marketplace endpoints (/api/v1/enquiries and /api/v1/offers) are enabled, incoming buyer/tenant enquiries and offers will appear here in real time."
      />
    </div>
  );
}
