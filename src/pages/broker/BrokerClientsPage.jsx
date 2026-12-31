import { useState } from 'react';
import { Users } from 'lucide-react';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';

export function BrokerClientsPage() {
  const [type, setType] = useState('all');

  return (
    <div className="space-y-5">
      <PageHeader
        title="My Clients"
        subtitle="Buyers and prospective tenants you are assisting across active listings."
      />

      <div className="inline-flex rounded-xl border border-[#E5E7EB] bg-white p-1">
        {[
          ['all', 'All Clients'],
          ['buyer', 'Buyers'],
          ['tenant', 'Prospective Tenants'],
        ].map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setType(k)}
            className={`rounded-lg px-4 py-1.5 text-xs font-semibold ${
              type === k ? 'bg-[#0F2442] text-white' : 'text-[#64748B]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <EmptyState
        icon={Users}
        title="No clients added yet"
        description="Buyer and tenant leads connected to your assigned listings will be managed here once /api/v1/enquiries is live."
      />
    </div>
  );
}
