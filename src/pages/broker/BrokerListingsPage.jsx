import { useEffect, useRef, useState } from 'react';
import {
  ImagePlus,
  Loader2,
  PauseCircle,
  PlayCircle,
  Plus,
  ShieldCheck,
  Sparkles,
  Tag,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { AiResultCard } from '../../components/common/AiResultCard';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';
import { brokerService } from '../../services/brokerService';

export function BrokerListingsPage() {
  const [listings, setListings] = useState([]);
  const [assignments, setAssignments] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState('all');
  const [busyId, setBusyId] = useState(null);
  const [aiOut, setAiOut] = useState(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({
    property_id: '',
    listing_type: 'sale',
    asking_price: '',
    currency: 'AED',
    headline: '',
    description: '',
  });
  const fileRefs = useRef({});

  const reload = async () => {
    try {
      const [items, assigns] = await Promise.all([
        brokerService.listListings(),
        brokerService.listAssignments().catch(() => []),
      ]);
      setListings(items);
      setAssignments(assigns.filter((a) => String(a.status).toLowerCase() === 'active'));
    } catch (err) {
      toast.error(err?.message || 'Unable to load listings.');
    }
  };

  useEffect(() => {
    let active = true;
    Promise.all([
      brokerService.listListings(),
      brokerService.listAssignments().catch(() => []),
    ])
      .then(([items, assigns]) => {
        if (!active) return;
        setListings(items);
        setAssignments(assigns.filter((a) => String(a.status).toLowerCase() === 'active'));
      })
      .catch((err) => {
        if (active) toast.error(err?.message || 'Unable to load listings.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const handleUploadPhotos = async (propertyId, fileList) => {
    const files = Array.from(fileList || []).slice(0, 5);
    if (files.length < 1) return;
    setBusyId(`img-${propertyId}`);
    try {
      await brokerService.uploadPropertyImages(propertyId, files);
      toast.success(`${files.length} photo(s) uploaded to Property #${propertyId}.`);
    } catch (err) {
      toast.error(err?.message || 'Photo upload failed.');
    } finally {
      setBusyId(null);
      if (fileRefs.current[propertyId]) fileRefs.current[propertyId].value = '';
    }
  };

  const handleCreateListing = async (e) => {
    e.preventDefault();
    if (!form.property_id || !form.asking_price) {
      toast.error('Select an assigned property and enter asking price.');
      return;
    }
    setCreating(true);
    try {
      await brokerService.createListing({
        property_id: Number(form.property_id),
        listing_type: form.listing_type,
        asking_price: Number(form.asking_price),
        currency: form.currency,
        headline: form.headline.trim() || undefined,
        description: form.description.trim() || undefined,
      });
      toast.success('Listing created!');
      setCreateOpen(false);
      setForm({ property_id: '', listing_type: 'sale', asking_price: '', currency: 'AED', headline: '', description: '' });
      reload();
    } catch (err) {
      toast.error(err?.message || 'Unable to create listing.');
    } finally {
      setCreating(false);
    }
  };

  const filtered = listings.filter((l) =>
    filter === 'all' ? true : String(l.status || '').toLowerCase() === filter
  );

  return (
    <div className="space-y-5">
      <PageHeader
        title="Assigned Listings & Photos"
        subtitle="Create listings, upload 4–5 gallery photos, publish/pause, run AI Listing Optimization, and inspect Property Trust."
        actions={
          <button
            type="button"
            onClick={() => setCreateOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#059669] px-4 py-2 text-xs font-semibold text-white hover:bg-[#047857]"
          >
            <Plus className="h-4 w-4" /> New Listing
          </button>
        }
      />

      <div className="flex flex-wrap gap-2">
        {['all', 'active', 'draft', 'paused', 'under_offer'].map((k) => (
          <button
            key={k}
            type="button"
            onClick={() => setFilter(k)}
            className={`rounded-xl border px-3.5 py-1.5 text-xs font-semibold capitalize ${
              filter === k
                ? 'border-[#0F2442] bg-[#0F2442] text-white'
                : 'border-[#E5E7EB] bg-white text-[#64748B]'
            }`}
          >
            {k.replace(/_/g, ' ')}
          </button>
        ))}
      </div>

      {aiOut && (
        <AiResultCard title={aiOut.title} data={aiOut.data} onClose={() => setAiOut(null)} />
      )}

      {assignments.length > 0 && (
        <section className="rounded-2xl border border-[#E5E7EB] bg-white p-4 space-y-2.5">
          <p className="text-xs font-bold uppercase tracking-wide text-[#0F2442]">
            Assigned Properties ({assignments.length})
          </p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {assignments.map((a) => (
              <div
                key={a.id}
                className="flex items-center justify-between gap-2 rounded-xl border border-[#E5E7EB] bg-[#FBF9FC] px-3 py-2 text-xs"
              >
                <div className="min-w-0">
                  <p className="truncate font-semibold text-[#0F172A]">
                    {a.property_name || a.property_title || `Property #${a.property_id}`}
                  </p>
                  <p className="text-[11px] text-[#64748B]">
                    ID #{a.property_id}{a.owner_name ? ` · Owner: ${a.owner_name}` : ''}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    setForm((p) => ({ ...p, property_id: String(a.property_id) }));
                    setCreateOpen(true);
                  }}
                  className="shrink-0 rounded-lg bg-[#059669] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#047857]"
                >
                  + List
                </button>
              </div>
            ))}
          </div>
        </section>
      )}

      {loading ? (
        <div className="text-xs text-[#64748B]">Loading listings...</div>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={Tag}
          title="No listings found"
          description="Accept an owner invitation on your dashboard or click New Listing to market an assigned property."
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {filtered.map((l) => {
            const isLive = ['active', 'published'].includes(String(l.status || '').toLowerCase());
            return (
              <div key={l.id} className="rounded-2xl border border-[#E5E7EB] bg-white p-4 space-y-3">
                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-bold text-[#0F172A]">
                      {l.headline || l.title || `Listing #${l.id}`}
                    </p>
                    <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-700">
                      {l.status}
                    </span>
                  </div>
                  <p className="mt-0.5 text-xs text-[#64748B]">
                    Property #{l.property_id} · {String(l.listing_type || '').toUpperCase()} ·{' '}
                    <span className="font-semibold text-[#0F2442]">
                      {l.currency || 'AED'} {Number(l.asking_price || l.price || 0).toLocaleString()}
                    </span>
                  </p>
                  {l.description && <p className="mt-1 line-clamp-2 text-xs text-[#475569]">{l.description}</p>}
                </div>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={busyId === `st-${l.id}`}
                    onClick={async () => {
                      setBusyId(`st-${l.id}`);
                      try {
                        if (isLive) {
                          await brokerService.pauseListing(l.id);
                          toast.success(`Listing #${l.id} paused.`);
                        } else {
                          await brokerService.publishListing(l.id);
                          toast.success(`Listing #${l.id} published.`);
                        }
                        reload();
                      } catch (err) {
                        toast.error(err?.message || 'Unable to update status.');
                      } finally {
                        setBusyId(null);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#E5E7EB] px-3 py-1.5 text-xs font-semibold text-[#0F2442]"
                  >
                    {isLive ? <PauseCircle className="h-3.5 w-3.5 text-amber-600" /> : <PlayCircle className="h-3.5 w-3.5 text-[#059669]" />}
                    {isLive ? 'Pause' : 'Publish'}
                  </button>
                  <button
                    type="button"
                    disabled={busyId === `opt-${l.id}`}
                    onClick={async () => {
                      setBusyId(`opt-${l.id}`);
                      try {
                        const data = await brokerService.aiOptimizeListing(l.id);
                        setAiOut({ title: `AI Listing Intelligence — Listing #${l.id}`, data });
                        toast.success('AI optimization ready.');
                      } catch (err) {
                        toast.error(err?.message || 'AI optimization unavailable.');
                      } finally {
                        setBusyId(null);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-3 py-1.5 text-xs font-semibold text-white"
                  >
                    {busyId === `opt-${l.id}` ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3 text-[#34D399]" />}
                    AI Optimize
                  </button>
                  <button
                    type="button"
                    disabled={busyId === `trust-${l.property_id}`}
                    onClick={async () => {
                      setBusyId(`trust-${l.property_id}`);
                      try {
                        const data = await brokerService.getPropertyTrustSummary(l.property_id);
                        setAiOut({ title: `Property Trust AI — Property #${l.property_id}`, data });
                      } catch (err) {
                        toast.error(err?.message || 'Trust summary unavailable.');
                      } finally {
                        setBusyId(null);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#E5E7EB] px-3 py-1.5 text-xs font-semibold text-[#0F2442]"
                  >
                    <ShieldCheck className="h-3.5 w-3.5 text-[#059669]" /> Trust Summary
                  </button>
                  <input
                    ref={(el) => { fileRefs.current[l.property_id] = el; }}
                    type="file"
                    multiple
                    accept="image/jpeg,image/png,image/webp"
                    className="hidden"
                    onChange={(e) => handleUploadPhotos(l.property_id, e.target.files)}
                  />
                  <button
                    type="button"
                    disabled={busyId === `img-${l.property_id}`}
                    onClick={() => fileRefs.current[l.property_id]?.click()}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#059669]/30 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-[#059669]"
                  >
                    <ImagePlus className="h-3.5 w-3.5" /> Add Photos (max 5)
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {createOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form onSubmit={handleCreateListing} className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-[#0F2442]">Create Listing</h2>
              <button type="button" onClick={() => setCreateOpen(false)}><X className="h-5 w-5 text-[#64748B]" /></button>
            </div>
            <select required value={form.property_id} onChange={(e) => setForm((p) => ({ ...p, property_id: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs">
              <option value="">Select assigned property...</option>
              {assignments.map((a) => (
                <option key={a.id} value={a.property_id}>
                  Property #{a.property_id}{(a.property_name || a.property_title) ? ` — ${a.property_name || a.property_title}` : ''}
                </option>
              ))}
            </select>
            <div className="grid grid-cols-2 gap-3">
              <select value={form.listing_type} onChange={(e) => setForm((p) => ({ ...p, listing_type: e.target.value }))} className="h-9 rounded-lg border border-[#E2E8F0] px-2.5 text-xs">
                <option value="sale">Sale</option>
                <option value="rent">Rent</option>
              </select>
              <input required type="number" min="1" placeholder="Asking Price (AED) *" value={form.asking_price} onChange={(e) => setForm((p) => ({ ...p, asking_price: e.target.value }))} className="h-9 rounded-lg border border-[#E2E8F0] px-2.5 text-xs" />
            </div>
            <input placeholder="Headline" value={form.headline} onChange={(e) => setForm((p) => ({ ...p, headline: e.target.value }))} className="h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs" />
            <textarea rows={3} placeholder="Property description" value={form.description} onChange={(e) => setForm((p) => ({ ...p, description: e.target.value }))} className="w-full rounded-lg border border-[#E2E8F0] px-2.5 py-2 text-xs" />
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={() => setCreateOpen(false)} className="rounded-lg border border-[#E5E7EB] px-3.5 py-1.5 text-xs font-semibold">Cancel</button>
              <button type="submit" disabled={creating} className="inline-flex items-center gap-1 rounded-lg bg-[#0F2442] px-4 py-1.5 text-xs font-semibold text-white">
                {creating && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Create
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
