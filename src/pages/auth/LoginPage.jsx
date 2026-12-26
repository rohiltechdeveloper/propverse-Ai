import { useState } from 'react';
import { zodResolver } from '@hookform/resolvers/zod';
import { Eye, EyeOff, Loader2, Lock, Mail, ShieldCheck } from 'lucide-react';
import { useForm } from 'react-hook-form';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { z } from 'zod';
import { PropverseLogo } from '../../components/layout/PropverseLogo';
import { useAuth } from '../../context/useAuth';

const loginSchema = z.object({
  email: z.string().trim().email('Enter a valid email address.'),
  password: z.string().min(6, 'Password must be at least 6 characters.'),
});

export function LoginPage() {
  const { isAuthenticated, isAuthorizedOwner, login, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [serverError, setServerError] = useState('');

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm({
    resolver: zodResolver(loginSchema),
    defaultValues: {
      email: '',
      password: '',
    },
  });

  if (isAuthenticated && isAuthorizedOwner) {
    const dest = location.state?.from?.pathname || '/owner/dashboard';
    return <Navigate to={dest} replace />;
  }

  const onSubmit = async (values) => {
    setSubmitting(true);
    setServerError('');
    try {
      const signedInUser = await login({
        email: values.email,
        password: values.password,
      });

      if (signedInUser.role === 'property_owner') {
        toast.success(`Welcome back, ${signedInUser.name}`);
        const dest = location.state?.from?.pathname || '/owner/dashboard';
        navigate(dest, { replace: true });
      } else {
        await logout();
        setServerError('This account does not have Property Owner access.');
        navigate('/unauthorized', { replace: true });
      }
    } catch (err) {
      const msg = err?.message || 'Unable to sign in. Please verify your credentials.';
      setServerError(msg);
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col justify-center bg-[#F8FAFC] px-4 py-10 sm:px-6">
      <div className="mx-auto w-full max-w-md">
        <div className="mb-6 flex justify-center">
          <PropverseLogo />
        </div>

        <div className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-sm sm:p-8">
          <div className="mb-6">
            <div className="inline-flex items-center gap-1.5 rounded-md bg-blue-50 px-2.5 py-1 text-xs font-medium text-[#2563EB]">
              <ShieldCheck className="h-3.5 w-3.5" />
              Property Owner Portal
            </div>
            <h1 className="mt-3 text-xl font-semibold tracking-tight text-[#0F172A]">
              Sign in to your portfolio
            </h1>
            <p className="mt-1 text-sm text-[#64748B]">
              Sign in with your Property Owner account to monitor properties, complaints, approvals, and maintenance passports.
            </p>
          </div>

          {serverError && (
            <div
              role="alert"
              className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-[#DC2626]"
            >
              {serverError}
            </div>
          )}

          <form onSubmit={handleSubmit(onSubmit)} className="space-y-4" noValidate>
            <div>
              <label htmlFor="login-email" className="block text-xs font-medium text-[#0F172A]">
                Owner Email
              </label>
              <div className="relative mt-1.5">
                <Mail
                  className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]"
                  aria-hidden="true"
                />
                <input
                  id="login-email"
                  type="email"
                  autoComplete="email"
                  {...register('email')}
                  placeholder="owner@company.ae"
                  className="h-10 w-full rounded-lg border border-[#E2E8F0] bg-white pl-9 pr-3 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                />
              </div>
              {errors.email && (
                <p className="mt-1 text-xs text-[#DC2626]">{errors.email.message}</p>
              )}
            </div>

            <div>
              <label htmlFor="login-password" className="block text-xs font-medium text-[#0F172A]">
                Password
              </label>
              <div className="relative mt-1.5">
                <Lock
                  className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]"
                  aria-hidden="true"
                />
                <input
                  id="login-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  {...register('password')}
                  placeholder="Enter your password"
                  className="h-10 w-full rounded-lg border border-[#E2E8F0] bg-white pl-9 pr-10 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-1 text-[#64748B] hover:text-[#0F172A]"
                >
                  {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
              {errors.password && (
                <p className="mt-1 text-xs text-[#DC2626]">{errors.password.message}</p>
              )}
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-[#2563EB] px-4 text-sm font-medium text-white transition-colors hover:bg-[#1D4ED8] disabled:opacity-60"
            >
              {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
              Sign In
            </button>
          </form>

          <p className="mt-5 text-center text-xs text-[#64748B]">
            New property owner?{' '}
            <Link to="/register" className="font-semibold text-[#2563EB] hover:underline">
              Create an owner account
            </Link>
          </p>
        </div>

        <p className="mt-5 text-center text-xs text-[#64748B]">
          PROPVERSE AI · Dubai Real Estate Maintenance Intelligence
        </p>
      </div>
    </div>
  );
}
