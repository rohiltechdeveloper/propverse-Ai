import { useState } from 'react';
import {
  Building2,
  Loader2,
  PauseCircle,
  PlayCircle,
  Plus,
  Sparkles,
  Tag,
  X,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import { EmptyState } from '../../components/common/EmptyState';
import { AiResultCard } from '../../components/common/AiResultCard';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { useAsyncData } from '../../hooks/useAsyncData';
import { marketplaceService } from '../../services/marketplaceService';
import { propertyService } from '../../services/propertyService';

function StatusPill({ status }) {
  const s = String(status || 'draft').toLowerCase();
  const cls =
    s === 'active' || s === 'published'
      ? 'bg-emerald-50 text-[#059669] border-emerald-200'
      : s === 'paused'
        ? 'bg-amber-50 text-amber-700 border-amber-200'
        : s === 'under_offer'
          ? 'bg-blue-50 text-[#0F2442] border-blue-200'
          : 'bg-slate-100 text-slate-600 border-slate-200';
  return (
    <span className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold capitalize ${cls}`}>
      {s.replace(/_/g, ' ')}
    </span>
  );
}

export function ListingsPage() {
  const { data: properties, loading: propsLoading } = useAsyncData(
    () => propertyService.getProperties(),
    []
  );
  const {
    data: listings,
    loading,
    error,
    refetch,
  } = useAsyncData(() => marketplaceService.listListings(), []);

  const [filter, setFilter] = useState('all');
  const [busyId, setBusyId] = useState(null);
  const [aiResults, setAiResults] = useState({});
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({
    property_id: '',
    listing_type: 'sale',
    price: '',
    currency: 'AED',
    title: '',
    description: '',
  });

  if (loading || propsLoading) return <LoadingSkeleton variant="cards" count={3} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  const items = (listings || []).filter((l) =>
    filter === 'all' ? true : String(l.status || '').toLowerCase() === filter
  );

  const handleToggleStatus = async (listing) => {
    setBusyId(listing.id);
    try {
      const isLive = ['active', 'published'].includes(String(listing.status || '').toLowerCase());
      if (isLive) {
        await marketplaceService.pauseListing(listing.id);
        toast.success(`Listing #${listing.id} paused.`);
      } else {
        await marketplaceService.publishListing(listing.id);
        toast.success(`Listing #${listing.id} published.`);
      }
      refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to update listing status.');
    } finally {
      setBusyId(null);
    }
  };

  const handleAiOptimize = async (listingId) => {
    setBusyId(`ai-${listingId}`);
    try {
      const res = await marketplaceService.aiOptimizeListing(listingId);
      setAiResults((prev) => ({ ...prev, [listingId]: res }));
      toast.success('AI Listing Optimization completed.');
    } catch (err) {
      toast.error(
        err?.message || 'AI Listing Optimization unavailable. Ensure the AI Engine server is running.'
      );
    } finally {
      setBusyId(null);
    }
  };

  const handleCreateListing = async (e) => {
    e.preventDefault();
    if (!form.property_id || !form.price) {
      toast.error('Please select a property and enter a price.');
      return;
    }
    setCreating(true);
    try {
      await marketplaceService.createListing({
        property_id: Number(form.property_id),
        listing_type: form.listing_type,
        asking_price: Number(form.price),
        currency: form.currency || 'AED',
        headline: form.title.trim() || undefined,
        description: form.description.trim() || undefined,
      });
      toast.success('Listing created!');
      setCreateOpen(false);
      setForm({ property_id: '', listing_type: 'sale', price: '', currency: 'AED', title: '', description: '' });
      refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to create listing.');
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="space-y-5">
      <PageHeader
        title="Property Listings"
        subtitle="Publish sale or rental listings, run AI Listing Optimization, and manage broker visibility."
        actions={
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setCreateOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#059669] px-4 py-2 text-xs font-semibold text-white hover:bg-[#047857]"
            >
              <Tag className="h-4 w-4" /> New Listing
            </button>
            <Link
              to="/owner/properties/new"
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#0F2442] px-4 py-2 text-xs font-semibold text-white hover:bg-[#000E26]"
            >
              <Plus className="h-4 w-4 text-[#34D399]" /> Add Property
            </Link>
          </div>
        }
      />

      <div className="flex flex-wrap gap-2">
        {[
          ['all', 'All'],
          ['active', 'Active'],
          ['draft', 'Draft'],
          ['paused', 'Paused'],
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

      {items.length === 0 ? (
        <EmptyState
          icon={Tag}
          title="No listings found"
          description="Create a sale or rental listing from any of your owned properties to attract buyers, tenants, and brokers."
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {items.map((l) => {
            const isLive = ['active', 'published'].includes(String(l.status || '').toLowerCase());
            const ai = aiResults[l.id];
            return (
              <div key={l.id} className="rounded-2xl border border-[#E5E7EB] bg-white p-4 shadow-xs space-y-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="truncate text-sm font-bold text-[#0F172A]">
                        {l.headline || l.title || l.property_title || `Listing #${l.id}`}
                      </p>
                      <StatusPill status={l.status} />
                    </div>
                    <p className="mt-0.5 text-xs text-[#64748B]">
                      Property #{l.property_id} · {String(l.listing_type || '').toUpperCase()} ·{' '}
                      <span className="font-semibold text-[#0F2442]">
                        {l.currency || 'AED'} {Number(l.asking_price || l.price || 0).toLocaleString()}
                      </span>
                    </p>
                  </div>
                </div>

                {l.description && (
                  <p className="line-clamp-2 text-xs text-[#475569]">{l.description}</p>
                )}

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    type="button"
                    disabled={busyId === l.id}
                    onClick={() => handleToggleStatus(l)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-[#E5E7EB] bg-white px-3 py-1.5 text-xs font-semibold text-[#0F2442] hover:bg-[#F8FAFC] disabled:opacity-50"
                  >
                    {busyId === l.id ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : isLive ? (
                      <PauseCircle className="h-3.5 w-3.5 text-amber-600" />
                    ) : (
                      <PlayCircle className="h-3.5 w-3.5 text-[#059669]" />
                    )}
                    {isLive ? 'Pause' : 'Publish'}
                  </button>

                  <button
                    type="button"
                    disabled={busyId === `ai-${l.id}`}
                    onClick={() => handleAiOptimize(l.id)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-[#0F2442] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#1a3a63] disabled:opacity-50"
                  >
                    {busyId === `ai-${l.id}` ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5 text-[#34D399]" />
                    )}
                    AI Optimize
                  </button>

                  <Link
                    to={`/owner/properties/${l.property_id}`}
                    className="ml-auto text-xs font-semibold text-[#059669] hover:underline"
                  >
                    View Property →
                  </Link>
                </div>

                {ai && (
                  <AiResultCard
                    title="AI Listing Intelligence"
                    data={ai}
                    onClose={() =>
                      setAiResults((prev) => {
                        const next = { ...prev };
                        delete next[l.id];
                        return next;
                      })
                    }
                  />
                )}
              </div>
            );
          })}
        </div>
      )}

      {(properties || []).length > 0 && (
        <section className="space-y-3">
          <h2 className="text-sm font-semibold text-[#0F172A]">Your Properties ({properties.length})</h2>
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

      {createOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form
            onSubmit={handleCreateListing}
            className="w-full max-w-md rounded-2xl border border-[#E5E7EB] bg-white p-5 shadow-xl space-y-3"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-[#0F2442]">Create Marketplace Listing</h2>
              <button type="button" onClick={() => setCreateOpen(false)} className="text-[#64748B] hover:text-[#0F172A]">
                <X className="h-5 w-5" />
              </button>
            </div>
            <div>
              <label className="text-xs font-semibold text-[#0F172A]">Property *</label>
              <select
                required
                value={form.property_id}
                onChange={(e) => setForm((p) => ({ ...p, property_id: e.target.value }))}
                className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs"
              >
                <option value="">Select property...</option>
                {(properties || []).map((p) => (
                  <option key={p.id} value={p.id}>
                    #{p.id} — {p.name} ({p.district})
                  </option>
                ))}
              </select>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-xs font-semibold text-[#0F172A]">Type</label>
                <select
                  value={form.listing_type}
                  onChange={(e) => setForm((p) => ({ ...p, listing_type: e.target.value }))}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs"
                >
                  <option value="sale">Sale</option>
                  <option value="rent">Rent</option>
                </select>
              </div>
              <div>
                <label className="text-xs font-semibold text-[#0F172A]">Price (AED) *</label>
                <input
                  required
                  type="number"
                  min="1"
                  value={form.price}
                  onChange={(e) => setForm((p) => ({ ...p, price: e.target.value }))}
                  placeholder="e.g. 2500000"
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs"
                />
              </div>
            </div>
            <div>
              <label className="text-xs font-semibold text-[#0F172A]">Headline</label>
              <input
                type="text"
                value={form.title}
                onChange={(e) => setForm((p) => ({ ...p, title: e.target.value }))}
                placeholder="e.g. Sea-View 3BR Villa in Dubai Marina"
                className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs"
              />
            </div>
            <div>
              <label className="text-xs font-semibold text-[#0F172A]">Description</label>
              <textarea
                rows={3}
                value={form.description}
                onChange={(e) => setForm((p) => ({ ...p, description: e.target.value }))}
                className="mt-1 w-full rounded-lg border border-[#E2E8F0] px-2.5 py-2 text-xs"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="rounded-lg border border-[#E5E7EB] px-3.5 py-2 text-xs font-semibold text-[#64748B]"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={creating}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#0F2442] px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
              >
                {creating && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Create Listing
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
