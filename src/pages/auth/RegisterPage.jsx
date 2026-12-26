import { useState } from 'react';
import { zodResolver } from '@hookform/resolvers/zod';
import { Building2, Eye, EyeOff, Loader2, Lock, Mail, Phone, ShieldCheck, User, Wrench } from 'lucide-react';
import { useForm } from 'react-hook-form';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { z } from 'zod';
import { PropverseLogo } from '../../components/manager/layout/PropverseLogo';
import { useAuth } from '../../context/useAuth';
import { managerService } from '../../services/managerService';

const registerSchema = z
  .object({
    name: z.string().trim().min(2, 'Full name is required.'),
    email: z.string().trim().email('Enter a valid email address.'),
    phone: z.string().trim().optional(),
    companyName: z.string().trim().optional(),
    reraId: z.string().trim().optional(),
    specialization: z.string().trim().optional(),
    city: z.string().trim().default('Dubai, UAE'),
    password: z.string().min(8, 'Password must be at least 8 characters.'),
    confirmPassword: z.string().min(1, 'Confirm your password.'),
  })
  .refine((data) => data.password === data.confirmPassword, {
    path: ['confirmPassword'],
    message: 'Passwords do not match.',
  });

export function RegisterPage() {
  const { isAuthenticated, isAuthorizedManager, updateUserState } = useAuth();
  const navigate = useNavigate();
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [serverError, setServerError] = useState('');

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm({
    resolver: zodResolver(registerSchema),
    defaultValues: {
      name: '',
      email: '',
      phone: '',
      companyName: '',
      reraId: '',
      specialization: '',
      city: 'Dubai, UAE',
      password: '',
      confirmPassword: '',
    },
  });

  if (isAuthenticated && isAuthorizedManager) {
    return <Navigate to="/manager/dashboard" replace />;
  }

  const onSubmit = async (values) => {
    setSubmitting(true);
    setServerError('');
    try {
      const { user } = await managerService.registerManager(values);
      updateUserState(user);
      toast.success(`Manager account created! Welcome, ${user.name}`);
      navigate('/manager/dashboard', { replace: true });
    } catch (err) {
      const msg = err?.message || 'Unable to create your manager account.';
      setServerError(msg);
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col justify-center bg-[#F8FAFC] px-4 py-10 sm:px-6">
      <div className="mx-auto w-full max-w-lg">
        <div className="mb-6 flex justify-center">
          <PropverseLogo />
        </div>

        <div className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-sm sm:p-8">
          <div className="mb-6">
            <div className="inline-flex items-center gap-1.5 rounded-md bg-blue-50 px-2.5 py-1 text-xs font-medium text-[#2563EB]">
              <ShieldCheck className="h-3.5 w-3.5" />
              Property Manager Registration
            </div>
            <h1 className="mt-3 text-xl font-semibold tracking-tight text-[#0F172A]">
              Create your manager account
            </h1>
            <p className="mt-1 text-sm text-[#64748B]">
              Register to manage assigned properties, tenants, AI complaint triage, technician dispatch, and owner approvals.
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
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label htmlFor="mgr-reg-name" className="block text-xs font-medium text-[#0F172A]">
                  Full Name *
                </label>
                <div className="relative mt-1.5">
                  <User className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                  <input
                    id="mgr-reg-name"
                    type="text"
                    {...register('name')}
                    placeholder="Alex Morgan"
                    className="h-10 w-full rounded-lg border border-[#E2E8F0] bg-white pl-9 pr-3 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                  />
                </div>
                {errors.name && <p className="mt-1 text-xs text-[#DC2626]">{errors.name.message}</p>}
              </div>

              <div>
                <label htmlFor="mgr-reg-email" className="block text-xs font-medium text-[#0F172A]">
                  Work Email *
                </label>
                <div className="relative mt-1.5">
                  <Mail className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                  <input
                    id="mgr-reg-email"
                    type="email"
                    autoComplete="email"
                    {...register('email')}
                    placeholder="manager@company.ae"
                    className="h-10 w-full rounded-lg border border-[#E2E8F0] bg-white pl-9 pr-3 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                  />
                </div>
                {errors.email && <p className="mt-1 text-xs text-[#DC2626]">{errors.email.message}</p>}
              </div>

              <div>
                <label htmlFor="mgr-reg-phone" className="block text-xs font-medium text-[#0F172A]">
                  Phone (Optional)
                </label>
                <div className="relative mt-1.5">
                  <Phone className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                  <input
                    id="mgr-reg-phone"
                    type="tel"
                    {...register('phone')}
                    placeholder="+971 50 000 0000"
                    className="h-10 w-full rounded-lg border border-[#E2E8F0] bg-white pl-9 pr-3 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                  />
                </div>
              </div>

              <div>
                <label htmlFor="mgr-reg-company" className="block text-xs font-medium text-[#0F172A]">
                  Management Company
                </label>
                <div className="relative mt-1.5">
                  <Building2 className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                  <input
                    id="mgr-reg-company"
                    type="text"
                    {...register('companyName')}
                    placeholder="Emirates FM LLC (optional)"
                    className="h-10 w-full rounded-lg border border-[#E2E8F0] bg-white pl-9 pr-3 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                  />
                </div>
              </div>

              <div>
                <label htmlFor="mgr-reg-rera" className="block text-xs font-medium text-[#0F172A]">
                  BRN / License Ref
                </label>
                <input
                  id="mgr-reg-rera"
                  type="text"
                  {...register('reraId')}
                  placeholder="Optional"
                  className="mt-1.5 h-10 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                />
              </div>

              <div>
                <label htmlFor="mgr-reg-spec" className="block text-xs font-medium text-[#0F172A]">
                  Specialization
                </label>
                <div className="relative mt-1.5">
                  <Wrench className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                  <input
                    id="mgr-reg-spec"
                    type="text"
                    {...register('specialization')}
                    placeholder="Residential Towers / HVAC"
                    className="h-10 w-full rounded-lg border border-[#E2E8F0] bg-white pl-9 pr-3 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                  />
                </div>
              </div>

              <div>
                <label htmlFor="mgr-reg-city" className="block text-xs font-medium text-[#0F172A]">
                  City
                </label>
                <input
                  id="mgr-reg-city"
                  type="text"
                  {...register('city')}
                  placeholder="Dubai, UAE"
                  className="mt-1.5 h-10 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                />
              </div>

              <div>
                <label htmlFor="mgr-reg-password" className="block text-xs font-medium text-[#0F172A]">
                  Password *
                </label>
                <div className="relative mt-1.5">
                  <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                  <input
                    id="mgr-reg-password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="new-password"
                    {...register('password')}
                    placeholder="Min. 8 characters"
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
                {errors.password && <p className="mt-1 text-xs text-[#DC2626]">{errors.password.message}</p>}
              </div>

              <div>
                <label htmlFor="mgr-reg-confirm" className="block text-xs font-medium text-[#0F172A]">
                  Confirm Password *
                </label>
                <div className="relative mt-1.5">
                  <Lock className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
                  <input
                    id="mgr-reg-confirm"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="new-password"
                    {...register('confirmPassword')}
                    placeholder="Repeat password"
                    className="h-10 w-full rounded-lg border border-[#E2E8F0] bg-white pl-9 pr-3 text-sm text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
                  />
                </div>
                {errors.confirmPassword && <p className="mt-1 text-xs text-[#DC2626]">{errors.confirmPassword.message}</p>}
              </div>
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-[#2563EB] px-4 text-sm font-medium text-white transition-colors hover:bg-[#1D4ED8] disabled:opacity-60"
            >
              {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
              Create Manager Account
            </button>
          </form>

          <p className="mt-5 text-center text-xs text-[#64748B]">
            Already have a manager account?{' '}
            <Link to="/login" className="font-semibold text-[#2563EB] hover:underline">
              Sign in
            </Link>
          </p>
        </div>

        <p className="mt-5 text-center text-xs text-[#64748B]">
          PROPVERSE AI · Dubai Real Estate Operations Platform
        </p>
      </div>
    </div>
  );
}
