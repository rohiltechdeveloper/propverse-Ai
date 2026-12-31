import { useState } from 'react';
import { Compass } from 'lucide-react';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';

export function BrokerDiscoverPage() {
  const [purpose, setPurpose] = useState('all');

  return (
    <div className="space-y-5">
      <PageHeader
        title="Discover Properties"
        subtitle="Explore properties open for broker mandates across sales and rentals."
      />

      <div className="inline-flex rounded-xl border border-[#E5E7EB] bg-white p-1">
        {[
          ['all', 'All'],
          ['sale', 'For Sale'],
          ['rent', 'For Rent'],
        ].map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setPurpose(k)}
            className={`rounded-lg px-4 py-1.5 text-xs font-semibold transition-colors ${
              purpose === k ? 'bg-[#0F2442] text-white' : 'text-[#64748B]'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <EmptyState
        icon={Compass}
        title="No marketplace listings yet"
        description="Once owners publish properties via /api/v1/listings, available sale and rental mandates will appear here for you to browse and request assignment."
      />
    </div>
  );
}
