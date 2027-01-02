import { useState } from 'react';
import { Building2, Loader2 } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { useAuth } from '../../context/AuthContext';

export function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await login({ email: email.trim(), password });
      toast.success('Welcome to PROPVERSE AI Broker Portal');
      navigate('/broker/dashboard', { replace: true });
    } catch (err) {
      toast.error(err?.message || 'Sign in failed.');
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
            <p className="text-xs text-[#64748B]">Broker Portal Sign In</p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3">
          <div>
            <label className="text-xs font-semibold text-[#0F172A]">Work Email</label>
            <input
              required
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="broker@agency.ae"
              className="mt-1 h-10 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
            />
          </div>
          <div>
            <label className="text-xs font-semibold text-[#0F172A]">Password</label>
            <input
              required
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Enter password"
              className="mt-1 h-10 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
            />
          </div>
          <button
            type="submit"
            disabled={busy}
            className="flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-[#0F2442] text-sm font-semibold text-white hover:bg-[#1a3a63] disabled:opacity-60"
          >
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            Sign In
          </button>
        </form>

        <p className="text-center text-xs text-[#64748B]">
          New broker?{' '}
          <Link to="/register" className="font-semibold text-[#059669] hover:underline">
            Create Broker Account
          </Link>
        </p>
      </div>
    </div>
  );
}
