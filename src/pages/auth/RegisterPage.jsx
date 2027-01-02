import { useState } from 'react';
import { Building2, Loader2 } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { useAuth } from '../../context/AuthContext';

export function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({
    name: '',
    email: '',
    phone: '',
    password: '',
    agency_name: '',
    rera_id: '',
  });

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await register({
        name: form.name.trim(),
        email: form.email.trim(),
        phone: form.phone.trim() || undefined,
        password: form.password,
        agency_name: form.agency_name.trim() || undefined,
        license_number: form.rera_id.trim() || undefined,
      });
      toast.success('Broker account created!');
      navigate('/broker/dashboard', { replace: true });
    } catch (err) {
      toast.error(err?.message || 'Registration failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#FBF9FC] p-4">
      <div className="w-full max-w-md rounded-2xl border border-[#E5E7EB] bg-white p-6 shadow-sm space-y-5">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#0F2442] text-white">
            <Building2 className="h-5 w-5 text-[#34D399]" />
          </div>
          <div>
            <p className="text-base font-bold text-[#0F2442]">
              PROPVERSE <span className="text-[#059669]">AI</span>
            </p>
            <p className="text-xs text-[#64748B]">Register as a RERA Broker</p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3">
          <input required placeholder="Full Name *" value={form.name} onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))} className="h-10 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
          <input required type="email" placeholder="Work Email *" value={form.email} onChange={(e) => setForm((p) => ({ ...p, email: e.target.value }))} className="h-10 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
          <input placeholder="Phone (+971...)" value={form.phone} onChange={(e) => setForm((p) => ({ ...p, phone: e.target.value }))} className="h-10 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
          <input placeholder="Agency / Brokerage Name" value={form.agency_name} onChange={(e) => setForm((p) => ({ ...p, agency_name: e.target.value }))} className="h-10 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
          <input placeholder="RERA / BRN Number (optional)" value={form.rera_id} onChange={(e) => setForm((p) => ({ ...p, rera_id: e.target.value }))} className="h-10 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
          <input required minLength={8} type="password" placeholder="Password (min. 8 chars) *" value={form.password} onChange={(e) => setForm((p) => ({ ...p, password: e.target.value }))} className="h-10 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
          <button
            type="submit"
            disabled={busy}
            className="flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-[#059669] text-sm font-semibold text-white hover:bg-[#047857] disabled:opacity-60"
          >
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            Create Account
          </button>
        </form>

        <p className="text-center text-xs text-[#64748B]">
          Already registered?{' '}
          <Link to="/login" className="font-semibold text-[#0F2442] hover:underline">
            Sign in
          </Link>
        </p>
      </div>
    </div>
  );
}
