import { useState } from 'react';
import { Loader2, MapPin, Search, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { AiResultCard } from '../../components/common/AiResultCard';
import { EmptyState } from '../../components/common/EmptyState';
import { PageHeader } from '../../components/common/PageHeader';
import { brokerService } from '../../services/brokerService';

const QUICK_PROMPTS = [
  '3BR villa for sale in Dubai Marina under 4M AED',
  '2BR apartment for rent in Downtown Dubai',
  'Commercial office space in Business Bay',
  'Furnished studio near Metro under 90k AED/yr',
];

export function BrokerDiscoverPage() {
  const [query, setQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [result, setResult] = useState(null);

  const runSearch = async (text) => {
    const q = (text ?? query).trim();
    if (!q) return;
    setQuery(q);
    setSearching(true);
    try {
      const data = await brokerService.searchPropertiesAI(q);
      setResult(data);
    } catch (err) {
      toast.error(err?.message || 'AI Property Discovery unavailable.');
    } finally {
      setSearching(false);
    }
  };

  const exactMatches = result?.exact_matches || result?.matches || result?.items || [];
  const nearMatches = result?.near_matches || [];
  const questions = result?.clarification_questions || [];

  return (
    <div className="space-y-5">
      <PageHeader
        title="AI Property Discovery"
        subtitle="Match buyer & tenant requirements using natural language powered by Propverse Discovery Agent."
      />

      <form
        onSubmit={(e) => {
          e.preventDefault();
          runSearch();
        }}
        className="flex gap-2"
      >
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="e.g., 3BR villa for sale in Dubai Marina under 4M AED with sea view"
            className="h-11 w-full rounded-xl border border-[#E5E7EB] bg-white pl-9 pr-3 text-sm"
          />
        </div>
        <button
          type="submit"
          disabled={searching}
          className="inline-flex items-center gap-1.5 rounded-xl bg-[#0F2442] px-5 py-2 text-sm font-semibold text-white disabled:opacity-50"
        >
          {searching ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4 text-[#34D399]" />}
          Search
        </button>
      </form>

      <div className="flex flex-wrap gap-2">
        {QUICK_PROMPTS.map((p) => (
          <button
            key={p}
            type="button"
            onClick={() => runSearch(p)}
            className="rounded-full border border-[#E5E7EB] bg-white px-3 py-1 text-[11px] font-medium text-[#0F2442] hover:border-[#059669] hover:text-[#059669]"
          >
            {p}
          </button>
        ))}
      </div>

      {questions.length > 0 && (
        <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-3 text-xs space-y-1">
          <p className="font-bold text-amber-900">AI Suggested Clarifications</p>
          <ul className="list-disc pl-4 text-amber-900 space-y-0.5">
            {questions.map((q, i) => <li key={i}>{q}</li>)}
          </ul>
        </div>
      )}

      {!result ? (
        <EmptyState
          icon={Sparkles}
          title="Ask AI to match buyer requirements"
          description="Enter budget, district, bedrooms, or purpose to rank exact and near-match properties."
        />
      ) : exactMatches.length === 0 && nearMatches.length === 0 ? (
        <AiResultCard title="AI Property Discovery Summary" data={result} />
      ) : (
        <div className="space-y-5">
          {exactMatches.length > 0 && (
            <section className="space-y-2.5">
              <h2 className="text-sm font-bold text-[#0F172A]">Exact Matches ({exactMatches.length})</h2>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {exactMatches.map((m, idx) => (
                  <div key={m.property_id || m.id || idx} className="rounded-2xl border border-emerald-200 bg-white p-4 space-y-1.5">
                    <div className="flex items-start justify-between gap-2">
                      <p className="text-sm font-bold text-[#0F172A]">{m.title || `Property #${m.property_id || m.id}`}</p>
                      {m.score !== undefined && (
                        <span className="shrink-0 rounded-md bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-[#059669]">
                          {Math.round(Number(m.score) * 100)}%
                        </span>
                      )}
                    </div>
                    <p className="flex items-center gap-1 text-xs text-[#64748B]">
                      <MapPin className="h-3 w-3" /> {m.location || m.district || m.area || 'Dubai'}
                    </p>
                    {(m.price || m.sale_price || m.rent_amount) && (
                      <p className="text-xs font-bold text-[#0F2442]">
                        {m.currency || 'AED'} {Number(m.price || m.sale_price || m.rent_amount).toLocaleString()}
                      </p>
                    )}
                    {m.match_reason && <p className="text-[11px] text-[#475569]">{m.match_reason}</p>}
                  </div>
                ))}
              </div>
            </section>
          )}
          {nearMatches.length > 0 && (
            <section className="space-y-2.5">
              <h2 className="text-sm font-bold text-[#0F172A]">Near Matches ({nearMatches.length})</h2>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {nearMatches.map((m, idx) => (
                  <div key={m.property_id || m.id || idx} className="rounded-2xl border border-[#E5E7EB] bg-white p-4 space-y-1">
                    <p className="text-sm font-bold text-[#0F172A]">{m.title || `Property #${m.property_id || m.id}`}</p>
                    <p className="text-xs text-[#64748B]">{m.location || m.district || m.area || 'Dubai'}</p>
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
