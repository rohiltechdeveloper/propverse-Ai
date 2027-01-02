import { AlertTriangle, CheckCircle2, Copy, ShieldAlert, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';

function humanLabel(key) {
  return String(key || '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function unwrapPayload(raw) {
  if (!raw || typeof raw !== 'object') return raw;
  return raw.insight || raw.analysis || raw.result || raw.report || raw.data || raw;
}

const SKIP_KEYS = new Set([
  'id',
  'property_id',
  'listing_id',
  'enquiry_id',
  'offer_id',
  'task_id',
  'idempotency_key',
  'source_fingerprint',
  'raw_response',
  'created_at',
  'updated_at',
]);

const HIGHLIGHT_KEYS = new Set([
  'score',
  'lead_score',
  'overall_score',
  'risk_score',
  'trust_score',
  'listing_score',
  'readiness_score',
  'confidence',
  'priority',
  'intent',
  'lead_tier',
  'risk_level',
  'overall_risk_level',
  'status',
  'recommendation',
  'recommended_action',
  'verdict',
  'decision',
  'publication_decision',
  'offer_strength',
  'tier',
  'urgency',
]);

const MESSAGE_KEYS = new Set([
  'suggested_message',
  'message',
  'draft_message',
  'draft',
  'body',
  'email_body',
  'whatsapp_message',
  'subject',
]);

const BAD_LIST_KEYS = /(risk|flag|warn|error|issue|missing|weakness|gap|mismatch|discrepanc|blocker|concern)/i;

function renderScalarBadge(key, value) {
  const str = typeof value === 'boolean' ? (value ? 'Yes' : 'No') : String(value);
  const low = str.toLowerCase();
  const isDanger =
    low === 'high' || low === 'critical' || low === 'blocked' || low === 'block_publication' || low === 'rejected';
  const isWarn = low === 'medium' || low === 'needs_review' || low === 'pending' || low === 'warm';
  const isGood =
    low === 'low' || low === 'hot' || low === 'strong' || low === 'verified' || low === 'approved' || low === 'ready';
  const cls = isDanger
    ? 'border-red-200 bg-red-50 text-[#DC2626]'
    : isWarn
      ? 'border-amber-200 bg-amber-50 text-amber-800'
      : isGood
        ? 'border-emerald-200 bg-emerald-50 text-[#059669]'
        : 'border-[#E5E7EB] bg-[#FBF9FC] text-[#0F2442]';

  return (
    <div key={key} className={`rounded-xl border px-3 py-2 ${cls}`}>
      <p className="text-[10px] font-semibold uppercase tracking-wide opacity-75">
        {humanLabel(key)}
      </p>
      <p className="mt-0.5 text-xs font-bold break-words">{str}</p>
    </div>
  );
}

function renderValueList(key, arr) {
  if (!arr.length) return null;
  const isBad = BAD_LIST_KEYS.test(key);
  return (
    <div
      key={key}
      className={`rounded-xl border p-3 text-xs space-y-1.5 ${
        isBad ? 'border-amber-200 bg-amber-50/60' : 'border-[#E5E7EB] bg-white'
      }`}
    >
      <p className="flex items-center gap-1.5 font-bold text-[#0F2442]">
        {isBad ? (
          <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
        ) : (
          <CheckCircle2 className="h-3.5 w-3.5 text-[#059669]" />
        )}
        {humanLabel(key)} ({arr.length})
      </p>
      <ul className="space-y-1 pl-4 list-disc text-[#334155]">
        {arr.map((item, idx) => {
          if (item === null || item === undefined) return null;
          if (typeof item !== 'object') return <li key={idx}>{String(item)}</li>;
          const label =
            item.title ||
            item.label ||
            item.name ||
            item.summary ||
            item.description ||
            item.message ||
            item.reason ||
            item.recommendation;
          if (label) {
            const extra = item.severity || item.risk_level || item.priority || item.status;
            return (
              <li key={idx}>
                <span className="font-medium text-[#0F172A]">{label}</span>
                {extra ? <span className="ml-1.5 text-[10px] uppercase text-[#64748B]">({extra})</span> : null}
              </li>
            );
          }
          return (
            <li key={idx}>
              {Object.entries(item)
                .filter(([, v]) => v !== null && v !== undefined && v !== '' && typeof v !== 'object')
                .slice(0, 4)
                .map(([k, v]) => `${humanLabel(k)}: ${v}`)
                .join(' · ')}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function renderObjectSection(key, obj) {
  const entries = Object.entries(obj || {}).filter(
    ([k, v]) => !SKIP_KEYS.has(k) && v !== null && v !== undefined && v !== '' && !(Array.isArray(v) && !v.length)
  );
  if (!entries.length) return null;
  return (
    <div key={key} className="rounded-xl border border-[#E5E7EB] bg-white p-3 text-xs space-y-2">
      <p className="font-bold text-[#0F2442]">{humanLabel(key)}</p>
      <div className="grid gap-1.5 sm:grid-cols-2">
        {entries.map(([k, v]) => {
          if (Array.isArray(v)) {
            return (
              <div key={k} className="sm:col-span-2">
                {renderValueList(k, v)}
              </div>
            );
          }
          if (typeof v === 'object') {
            return (
              <div key={k} className="sm:col-span-2 rounded-lg bg-[#FBF9FC] p-2 border border-[#E5E7EB]">
                <p className="text-[10px] font-bold uppercase text-[#64748B]">{humanLabel(k)}</p>
                <p className="mt-0.5 text-[#334155]">
                  {Object.entries(v)
                    .filter(([, nv]) => nv !== null && nv !== undefined && typeof nv !== 'object')
                    .map(([nk, nv]) => `${humanLabel(nk)}: ${nv}`)
                    .join(' · ') || '—'}
                </p>
              </div>
            );
          }
          return (
            <div key={k} className="rounded-lg bg-[#FBF9FC] px-2.5 py-1.5">
              <span className="text-[10px] font-semibold uppercase text-[#64748B]">{humanLabel(k)}: </span>
              <span className="font-medium text-[#0F172A]">
                {typeof v === 'boolean' ? (v ? 'Yes' : 'No') : String(v)}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function AiResultCard({ title, data, onClose }) {
  if (!data) return null;

  const payload = unwrapPayload(data);
  const isAdvisory =
    data.advisory_only === true ||
    payload?.advisory_only === true ||
    data.human_review_required === true ||
    payload?.human_review_required === true;

  const entries =
    payload && typeof payload === 'object' && !Array.isArray(payload)
      ? Object.entries(payload).filter(
          ([k, v]) =>
            !SKIP_KEYS.has(k) &&
            k !== 'advisory_only' &&
            k !== 'can_auto_accept' &&
            k !== 'human_review_required' &&
            v !== null &&
            v !== undefined &&
            v !== '' &&
            !(Array.isArray(v) && !v.length)
        )
      : [];

  const highlights = entries.filter(
    ([k, v]) => HIGHLIGHT_KEYS.has(k) && (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean')
  );
  const messages = entries.filter(([k, v]) => MESSAGE_KEYS.has(k) && typeof v === 'string');
  const summaries = entries.filter(
    ([k, v]) =>
      !HIGHLIGHT_KEYS.has(k) &&
      !MESSAGE_KEYS.has(k) &&
      (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean')
  );
  const lists = entries.filter(([, v]) => Array.isArray(v));
  const nestedObjects = entries.filter(([, v]) => v && typeof v === 'object' && !Array.isArray(v));

  return (
    <div className="rounded-2xl border border-emerald-200 bg-emerald-50/50 p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <p className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-[#0F2442]">
            <Sparkles className="h-4 w-4 text-[#059669]" />
            {title}
          </p>
          {isAdvisory && (
            <span className="inline-flex items-center gap-1 rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-800">
              <ShieldAlert className="h-3 w-3" /> Advisory Only
            </span>
          )}
        </div>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close AI result"
            className="rounded-md p-1 text-[#64748B] hover:bg-white hover:text-[#0F172A]"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      {typeof payload === 'string' && (
        <div className="rounded-xl border border-[#E5E7EB] bg-white p-3 text-xs text-[#0F172A] whitespace-pre-wrap">
          {payload}
        </div>
      )}

      {highlights.length > 0 && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
          {highlights.map(([k, v]) => renderScalarBadge(k, v))}
        </div>
      )}

      {messages.length > 0 &&
        messages.map(([k, v]) => (
          <div key={k} className="rounded-xl border border-emerald-200 bg-white p-3 text-xs space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <p className="font-bold text-[#0F2442]">{humanLabel(k)}</p>
              <button
                type="button"
                onClick={() => {
                  navigator.clipboard?.writeText(v);
                  toast.success('Copied to clipboard.');
                }}
                className="inline-flex items-center gap-1 rounded-md border border-[#E5E7EB] px-2 py-0.5 text-[10px] font-semibold text-[#0F2442] hover:bg-[#F8FAFC]"
              >
                <Copy className="h-3 w-3" /> Copy
              </button>
            </div>
            <p className="whitespace-pre-wrap text-[#1E293B] leading-relaxed">{v}</p>
          </div>
        ))}

      {summaries.length > 0 && (
        <div className="grid gap-2 sm:grid-cols-2">
          {summaries.map(([k, v]) => (
            <div key={k} className="rounded-xl border border-[#E5E7EB] bg-white px-3 py-2 text-xs">
              <p className="text-[10px] font-semibold uppercase tracking-wide text-[#64748B]">
                {humanLabel(k)}
              </p>
              <p className="mt-0.5 text-[#0F172A] whitespace-pre-wrap break-words">
                {typeof v === 'boolean' ? (v ? 'Yes' : 'No') : String(v)}
              </p>
            </div>
          ))}
        </div>
      )}

      {lists.map(([k, v]) => renderValueList(k, v))}
      {nestedObjects.map(([k, v]) => renderObjectSection(k, v))}

      <details className="pt-1">
        <summary className="cursor-pointer text-[10px] font-semibold text-[#64748B] hover:text-[#0F2442]">
          View raw JSON payload
        </summary>
        <pre className="mt-1.5 max-h-48 overflow-auto rounded-lg border border-[#E5E7EB] bg-white p-2.5 text-[10px] text-[#334155] whitespace-pre-wrap">
          {JSON.stringify(data, null, 2)}
        </pre>
      </details>
    </div>
  );
}
