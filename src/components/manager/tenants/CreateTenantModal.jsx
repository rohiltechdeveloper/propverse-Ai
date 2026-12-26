import { useMemo, useState } from 'react';
import { Check, Copy, Eye, EyeOff, KeyRound, Loader2, RefreshCw, ShieldCheck, X } from 'lucide-react';
import { toast } from 'sonner';

function generateTempPassword() {
  const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789';
  let out = 'Pv@';
  for (let i = 0; i < 9; i += 1) {
    out += chars[Math.floor(Math.random() * chars.length)];
  }
  return out;
}

export function CreateTenantModal({
  open,
  onClose,
  properties = [],
  units = [],
  defaultPropertyId = '',
  onCreate,
  onCreated,
}) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [phone, setPhone] = useState('');
  const [propertyId, setPropertyId] = useState(defaultPropertyId || properties[0]?.id || '');
  const [unitId, setUnitId] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [createdResult, setCreatedResult] = useState(null);
  const [copiedField, setCopiedField] = useState('');

  const activePropertyId = propertyId || defaultPropertyId || properties[0]?.id || '';

  const availableUnits = useMemo(
    () =>
      (units || []).filter(
        (u) => String(u.propertyId) === String(activePropertyId) && !u.occupied
      ),
    [units, activePropertyId]
  );

  if (!open) return null;

  const resetAndClose = () => {
    setName('');
    setEmail('');
    setPhone('');
    setUnitId('');
    setPassword('');
    setError('');
    setCreatedResult(null);
    setCopiedField('');
    onClose();
  };

  const handleCopy = async (label, value) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedField(label);
      toast.success(`${label} copied`);
      setTimeout(() => setCopiedField(''), 1800);
    } catch {
      toast.error('Clipboard copy failed — please copy manually.');
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    if (!name.trim() || !email.trim() || !activePropertyId) {
      setError('Full name, login email/username, and property are required.');
      return;
    }
    if (password && password.length < 8) {
      setError('Password must be at least 8 characters (or leave blank to auto-generate).');
      return;
    }
    setSubmitting(true);
    try {
      const result = await onCreate({
        name,
        email,
        phone,
        password,
        propertyId: activePropertyId,
        unitId: unitId || null,
      });
      setCreatedResult(result);
      toast.success(`Tenant login created for ${result?.tenant?.name || name}`);
      await onCreated?.();
    } catch (err) {
      setError(err?.message || 'Unable to create tenant account.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
      <div className="w-full max-w-md rounded-xl border border-[#E2E8F0] bg-white shadow-xl">
        <div className="flex items-center justify-between border-b border-[#E2E8F0] px-5 py-4">
          <div className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-[#2563EB]" />
            <h2 className="text-base font-semibold text-[#0F172A]">
              {createdResult ? 'Tenant Login Credentials' : 'Create Tenant Account'}
            </h2>
          </div>
          <button type="button" onClick={resetAndClose} aria-label="Close modal">
            <X className="h-4 w-4 text-[#64748B]" />
          </button>
        </div>

        {createdResult ? (
          <div className="space-y-4 p-5 text-xs">
            <div className="flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-emerald-900">
              <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-700" />
              <p>
                <strong>Save these login details now.</strong> The password is hashed securely in the database and will not be shown again.
              </p>
            </div>

            <div className="space-y-2.5 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[#64748B]">Tenant</span>
                <span className="font-semibold text-[#0F172A]">{createdResult.tenant?.name}</span>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-[#64748B]">Property / Unit</span>
                <span className="font-semibold text-[#0F172A]">
                  {createdResult.tenant?.property_name}
                  {createdResult.tenant?.unit_number ? ` · Unit ${createdResult.tenant.unit_number}` : ''}
                </span>
              </div>
              <div className="flex items-center justify-between gap-2 border-t border-[#E2E8F0] pt-2.5">
                <div>
                  <p className="text-[11px] text-[#64748B]">Login Username / Email</p>
                  <p className="font-mono text-sm font-semibold text-[#0F172A]">
                    {createdResult.credentials?.login_email}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => handleCopy('Email', createdResult.credentials?.login_email || '')}
                  className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] bg-white px-2.5 py-1 text-[11px] font-medium hover:bg-slate-50"
                >
                  {copiedField === 'Email' ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                  Copy
                </button>
              </div>
              <div className="flex items-center justify-between gap-2 border-t border-[#E2E8F0] pt-2.5">
                <div>
                  <p className="text-[11px] text-[#64748B]">
                    Password {createdResult.credentials?.generated ? '(Auto-generated)' : ''}
                  </p>
                  <p className="font-mono text-sm font-semibold text-[#0F172A]">
                    {createdResult.credentials?.password}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => handleCopy('Password', createdResult.credentials?.password || '')}
                  className="inline-flex items-center gap-1 rounded border border-[#E2E8F0] bg-white px-2.5 py-1 text-[11px] font-medium hover:bg-slate-50"
                >
                  {copiedField === 'Password' ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                  Copy
                </button>
              </div>
            </div>

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() =>
                  handleCopy(
                    'All credentials',
                    `PROPVERSE AI Tenant Login\nUsername/Email: ${createdResult.credentials?.login_email}\nPassword: ${createdResult.credentials?.password}\nProperty: ${createdResult.tenant?.property_name}${createdResult.tenant?.unit_number ? ` (Unit ${createdResult.tenant.unit_number})` : ''}`
                  )
                }
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#2563EB] bg-white px-3.5 py-2 font-semibold text-[#2563EB] hover:bg-blue-50"
              >
                <Copy className="h-3.5 w-3.5" /> Copy All
              </button>
              <button
                type="button"
                onClick={resetAndClose}
                className="rounded-lg bg-[#2563EB] px-4 py-2 font-semibold text-white hover:bg-[#1D4ED8]"
              >
                Done
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="space-y-3.5 p-5 text-xs">
            {error && (
              <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[#DC2626]">
                {error}
              </div>
            )}

            <div>
              <label className="block font-medium text-[#0F172A]">Tenant Full Name *</label>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Nadia Al Mansoori"
                className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
                required
              />
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="block font-medium text-[#0F172A]">Login Email / Username *</label>
                <input
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="tenant@email.com"
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs"
                  required
                />
              </div>
              <div>
                <label className="block font-medium text-[#0F172A]">Phone (Optional)</label>
                <input
                  type="tel"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="+971 50 000 0000"
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="block font-medium text-[#0F172A]">Property *</label>
                <select
                  value={activePropertyId}
                  onChange={(e) => {
                    setPropertyId(e.target.value);
                    setUnitId('');
                  }}
                  disabled={Boolean(defaultPropertyId)}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-2.5 text-xs disabled:bg-slate-50"
                >
                  {properties.map((p) => (
                    <option key={p.id} value={p.id}>
                      #{p.id} — {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block font-medium text-[#0F172A]">Assign Vacant Unit</label>
                <select
                  value={unitId}
                  onChange={(e) => setUnitId(e.target.value)}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-2.5 text-xs"
                >
                  <option value="">Unassigned (link later)</option>
                  {availableUnits.map((u) => (
                    <option key={u.id} value={u.id}>
                      Unit {u.unitNumber}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between">
                <label className="block font-medium text-[#0F172A]">Password (min 8 chars)</label>
                <button
                  type="button"
                  onClick={() => {
                    setPassword(generateTempPassword());
                    setShowPassword(true);
                  }}
                  className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#2563EB] hover:underline"
                >
                  <RefreshCw className="h-3 w-3" /> Generate
                </button>
              </div>
              <div className="relative mt-1">
                <input
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Leave blank to auto-generate"
                  className="h-9 w-full rounded-lg border border-[#E2E8F0] pl-3 pr-9 text-xs font-mono"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((s) => !s)}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[#64748B]"
                  aria-label="Toggle password visibility"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={resetAndClose}
                className="rounded-lg border border-[#E2E8F0] px-3.5 py-2 font-medium"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-4 py-2 font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60"
              >
                {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Create Tenant Login
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
