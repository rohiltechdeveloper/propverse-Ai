import { useState } from 'react';
import { Building2, Plus, Tag } from 'lucide-react';
import { Link } from 'react-router-dom';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { useAsyncData } from '../../hooks/useAsyncData';
import { propertyService } from '../../services/propertyService';

export function ListingsPage() {
  const { data: properties, loading, error, refetch } = useAsyncData(
    () => propertyService.getProperties(),
    []
  );
  const [filter, setFilter] = useState('all');

  if (loading) return <LoadingSkeleton variant="cards" count={3} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-5">
      <PageHeader
        title="Property Listings"
        subtitle="Publish sale or rental listings for your owned properties and control broker visibility."
        actions={
          <Link
            to="/owner/properties/new"
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#0F2442] px-4 py-2 text-xs font-semibold text-white hover:bg-[#000E26]"
          >
            <Plus className="h-4 w-4 text-[#34D399]" /> Add Property
          </Link>
        }
      />

      <div className="flex flex-wrap gap-2">
        {[
          ['all', 'All'],
          ['active', 'Active'],
          ['draft', 'Draft'],
          ['under_offer', 'Under Offer'],
          ['closed', 'Closed'],
        ].map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setFilter(k)}
            className={`rounded-xl border px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              filter === k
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
        title="Marketplace Listings API Pending"
        description="Once backend migration 006_marketplace_mysql.sql (/api/v1/listings) is deployed, you can publish, pause, and assign brokers to your properties directly here."
      />

      {(properties || []).length > 0 && (
        <section className="space-y-3">
          <h2 className="text-sm font-semibold text-[#0F172A]">Your Properties Ready to List ({properties.length})</h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {properties.map((p) => (
              <Link
                key={p.id}
                to={`/owner/properties/${p.id}`}
                className="flex items-center gap-3 rounded-2xl border border-[#E5E7EB] bg-white p-3.5 shadow-xs hover:border-[#059669]"
              >
                <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[#F5F3F6] text-[#0F2442]">
                  <Building2 className="h-5 w-5" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-semibold text-[#0F172A]">{p.name}</p>
                  <p className="truncate text-xs text-[#64748B]">
                    ID #{p.id} · {p.district} · {p.totalUnits} units
                  </p>
                </div>
              </Link>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
