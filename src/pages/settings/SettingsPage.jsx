import { useState } from 'react';
import { zodResolver } from '@hookform/resolvers/zod';
import { Bell, KeyRound, Loader2, LogOut, Save, ShieldCheck, User } from 'lucide-react';
import { useForm } from 'react-hook-form';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { z } from 'zod';
import { PageHeader } from '../../components/common/PageHeader';
import { ENV } from '../../config/env';
import { useAuth } from '../../context/useAuth';
import { authService } from '../../services/authService';

const profileSchema = z.object({
  name: z.string().trim().min(2, 'Full name is required.'),
  email: z.string().trim().email('Enter a valid email address.'),
  phone: z.string().trim().min(7, 'Enter a valid contact phone number.'),
  companyName: z.string().trim().min(2, 'Company or portfolio name is required.'),
  timezone: z.string().trim().min(2, 'Timezone is required.'),
});

const passwordSchema = z
  .object({
    currentPassword: z.string().min(6, 'Enter your current password.'),
    newPassword: z
      .string()
      .min(8, 'New password must be at least 8 characters.')
      .regex(/[A-Z]/, 'Include at least one uppercase letter.')
      .regex(/[0-9]/, 'Include at least one number.'),
    confirmPassword: z.string().min(1, 'Please confirm your new password.'),
  })
  .refine((vals) => vals.newPassword === vals.confirmPassword, {
    path: ['confirmPassword'],
    message: 'New password and confirmation do not match.',
  });

export function SettingsPage() {
  const { user, updateUserState, logout } = useAuth();
  const navigate = useNavigate();

  const [savingProfile, setSavingProfile] = useState(false);
  const [savingPassword, setSavingPassword] = useState(false);
  const [savingPrefs, setSavingPrefs] = useState(false);
  const [thresholdInput, setThresholdInput] = useState(
    String(user?.approvalThresholdAed ?? 5000)
  );
  const [savingThreshold, setSavingThreshold] = useState(false);
  const [prefs, setPrefs] = useState(
    user?.notificationPreferences || {
      criticalSmsAlerts: true,
      approvalEmailAlerts: true,
      weeklyDigest: true,
      aiPredictiveAlerts: true,
      repairCompletionAlerts: true,
      managerActivityAlerts: true,
    }
  );

  const onSaveThreshold = async (e) => {
    e.preventDefault();
    setSavingThreshold(true);
    try {
      const updated = await authService.updateApprovalThreshold(thresholdInput);
      updateUserState(updated);
      toast.success('Approval threshold updated');
    } catch (err) {
      toast.error(err?.message || 'Unable to update approval threshold.');
    } finally {
      setSavingThreshold(false);
    }
  };

  const profileForm = useForm({
    resolver: zodResolver(profileSchema),
    defaultValues: {
      name: user?.name || '',
      email: user?.email || '',
      phone: user?.phone || '',
      companyName: user?.companyName || '',
      timezone: user?.timezone || 'Asia/Dubai (GST)',
    },
  });

  const passwordForm = useForm({
    resolver: zodResolver(passwordSchema),
    defaultValues: {
      currentPassword: '',
      newPassword: '',
      confirmPassword: '',
    },
  });

  const onSaveProfile = async (values) => {
    setSavingProfile(true);
    try {
      const updated = await authService.updateProfile(values);
      updateUserState(updated);
      toast.success('Owner profile updated successfully');
    } catch (err) {
      toast.error(err?.message || 'Unable to update profile');
    } finally {
      setSavingProfile(false);
    }
  };

  const onTogglePreference = async (key) => {
    const nextPrefs = { ...prefs, [key]: !prefs[key] };
    setSavingPrefs(true);
    try {
      const saved = await authService.updateNotificationPreferences(nextPrefs);
      setPrefs(saved);
      updateUserState({ ...user, notificationPreferences: saved });
      toast.success('Notification preference updated');
    } catch (err) {
      toast.error(err?.message || 'Failed to update notification preferences');
    } finally {
      setSavingPrefs(false);
    }
  };

  const onChangePassword = async (values) => {
    setSavingPassword(true);
    try {
      const res = await authService.changePassword({
        currentPassword: values.currentPassword,
        newPassword: values.newPassword,
      });
      toast.success(res?.message || 'Password updated successfully');
      passwordForm.reset();
    } catch (err) {
      toast.error(err?.message || 'Unable to change password');
    } finally {
      setSavingPassword(false);
    }
  };

  const handleLogout = async () => {
    await logout();
    toast.success('Signed out successfully');
    navigate('/login', { replace: true });
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings"
        subtitle="Manage your owner profile, contact details, notification alerts, and account security."
      />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Owner Profile & Contact Information */}
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-xs lg:col-span-7">
          <div className="mb-5 flex items-center gap-2 border-b border-[#E2E8F0] pb-3">
            <User className="h-4 w-4 text-[#2563EB]" />
            <h2 className="text-base font-semibold text-[#0F172A]">
              Owner Profile & Contact Information
            </h2>
          </div>

          <form onSubmit={profileForm.handleSubmit(onSaveProfile)} className="space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="prof-name" className="block text-xs font-medium text-[#0F172A]">
                  Full Name
                </label>
                <input
                  id="prof-name"
                  type="text"
                  {...profileForm.register('name')}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm text-[#0F172A]"
                />
                {profileForm.formState.errors.name && (
                  <p className="mt-1 text-xs text-[#DC2626]">
                    {profileForm.formState.errors.name.message}
                  </p>
                )}
              </div>

              <div>
                <label htmlFor="prof-email" className="block text-xs font-medium text-[#0F172A]">
                  Email Address
                </label>
                <input
                  id="prof-email"
                  type="email"
                  {...profileForm.register('email')}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm text-[#0F172A]"
                />
                {profileForm.formState.errors.email && (
                  <p className="mt-1 text-xs text-[#DC2626]">
                    {profileForm.formState.errors.email.message}
                  </p>
                )}
              </div>

              <div>
                <label htmlFor="prof-phone" className="block text-xs font-medium text-[#0F172A]">
                  Contact Phone (UAE)
                </label>
                <input
                  id="prof-phone"
                  type="text"
                  {...profileForm.register('phone')}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm text-[#0F172A]"
                />
                {profileForm.formState.errors.phone && (
                  <p className="mt-1 text-xs text-[#DC2626]">
                    {profileForm.formState.errors.phone.message}
                  </p>
                )}
              </div>

              <div>
                <label htmlFor="prof-company" className="block text-xs font-medium text-[#0F172A]">
                  Portfolio / Holding Entity
                </label>
                <input
                  id="prof-company"
                  type="text"
                  {...profileForm.register('companyName')}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm text-[#0F172A]"
                />
                {profileForm.formState.errors.companyName && (
                  <p className="mt-1 text-xs text-[#DC2626]">
                    {profileForm.formState.errors.companyName.message}
                  </p>
                )}
              </div>

              <div>
                <label htmlFor="prof-tz" className="block text-xs font-medium text-[#0F172A]">
                  Timezone
                </label>
                <select
                  id="prof-tz"
                  {...profileForm.register('timezone')}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm text-[#0F172A]"
                >
                  <option value="Asia/Dubai (GST)">Asia/Dubai (GST, UTC+4)</option>
                  <option value="UTC">UTC</option>
                </select>
              </div>

              <div>
                <label className="block text-xs font-medium text-[#64748B]">
                  RERA Owner / ORN Reference
                </label>
                <input
                  type="text"
                  disabled
                  value={user?.reraOwnerId || 'ORN-DXB-44918'}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 text-sm text-[#64748B]"
                />
              </div>
            </div>

            <div className="pt-2">
              <button
                type="submit"
                disabled={savingProfile}
                className="inline-flex items-center gap-2 rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60"
              >
                {savingProfile ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                Save Profile Changes
              </button>
            </div>
          </form>
        </section>

        {/* Account & Session Info */}
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-xs space-y-4 lg:col-span-5">
          <div className="flex items-center gap-2 border-b border-[#E2E8F0] pb-3">
            <ShieldCheck className="h-4 w-4 text-[#2563EB]" />
            <h2 className="text-base font-semibold text-[#0F172A]">Account & Role Scope</h2>
          </div>

          <div className="space-y-3 text-xs">
            <div className="flex items-center justify-between rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3">
              <span className="text-[#64748B]">Assigned Portal Role</span>
              <span className="font-semibold text-[#0F172A]">
                Property Owner ({user?.role || 'property_owner'})
              </span>
            </div>
            <div className="flex items-center justify-between rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3">
              <span className="text-[#64748B]">API Integration Mode</span>
              <span className="font-semibold text-[#2563EB]">
                {ENV.API_BASE_URL}
              </span>
            </div>
            <div className="flex items-center justify-between rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3">
              <span className="text-[#64748B]">Role Separation</span>
              <span className="font-medium text-[#64748B]">Owner Only (Separate Manager App)</span>
            </div>
          </div>

          <form onSubmit={onSaveThreshold} className="space-y-2 border-t border-[#E2E8F0] pt-4">
            <label htmlFor="approval-threshold" className="block text-xs font-semibold text-[#0F172A]">
              Major Repair Approval Threshold (AED)
            </label>
            <p className="text-[11px] text-[#64748B]">
              Repairs above this value trigger owner approval. Tier 1 emergency safety actions always proceed immediately.
            </p>
            <div className="flex items-center gap-2 pt-1">
              <input
                id="approval-threshold"
                type="number"
                min={0}
                step={250}
                value={thresholdInput}
                onChange={(e) => setThresholdInput(e.target.value)}
                className="h-9 flex-1 rounded-lg border border-[#E2E8F0] px-3 text-sm text-[#0F172A]"
              />
              <button
                type="submit"
                disabled={savingThreshold}
                className="h-9 rounded-lg bg-[#2563EB] px-3.5 text-xs font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60"
              >
                {savingThreshold ? 'Saving...' : 'Save'}
              </button>
            </div>
          </form>

          <div className="pt-2 border-t border-[#E2E8F0]">
            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex w-full items-center justify-center gap-2 rounded-lg border border-red-200 bg-red-50/50 px-4 py-2 text-xs font-semibold text-[#DC2626] hover:bg-red-50"
            >
              <LogOut className="h-4 w-4" />
              Sign Out of Owner Session
            </button>
          </div>
        </section>

        {/* Notification Preferences */}
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-xs lg:col-span-6">
          <div className="mb-4 flex items-center gap-2 border-b border-[#E2E8F0] pb-3">
            <Bell className="h-4 w-4 text-[#2563EB]" />
            <h2 className="text-base font-semibold text-[#0F172A]">
              Notification Preferences
            </h2>
          </div>

          <div className="divide-y divide-[#E2E8F0]">
            {[
              {
                key: 'criticalSmsAlerts',
                title: 'Tier 1 Critical Emergency Alerts',
                desc: 'Immediate SMS and push escalation for life-safety, fire, and flooding incidents.',
              },
              {
                key: 'approvalEmailAlerts',
                title: 'Approval & Quotation Requests',
                desc: 'Notify when technicians submit cost estimates requiring owner sign-off.',
              },
              {
                key: 'aiPredictiveAlerts',
                title: 'AI Predictive Maintenance Digests',
                desc: 'Alerts when PROPVERSE AI detects repeated complaints or aging asset risk.',
              },
              {
                key: 'repairCompletionAlerts',
                title: 'Repair Verification Sign-Offs',
                desc: 'Alert when field repairs are marked complete and awaiting verification.',
              },
              {
                key: 'weeklyDigest',
                title: 'Weekly Portfolio Summary',
                desc: 'Monday morning overview of open complaints and maintenance spend.',
              },
            ].map((item) => (
              <div key={item.key} className="flex items-center justify-between gap-4 py-3">
                <div>
                  <p className="text-xs font-semibold text-[#0F172A]">{item.title}</p>
                  <p className="text-[11px] text-[#64748B]">{item.desc}</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={Boolean(prefs[item.key])}
                  disabled={savingPrefs}
                  onClick={() => onTogglePreference(item.key)}
                  className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors ${
                    prefs[item.key] ? 'bg-[#2563EB]' : 'bg-slate-200'
                  }`}
                >
                  <span
                    className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow transition-transform ${
                      prefs[item.key] ? 'translate-x-5' : 'translate-x-0'
                    }`}
                  />
                </button>
              </div>
            ))}
          </div>
        </section>

        {/* Password Change */}
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-xs lg:col-span-6">
          <div className="mb-4 flex items-center gap-2 border-b border-[#E2E8F0] pb-3">
            <KeyRound className="h-4 w-4 text-[#2563EB]" />
            <h2 className="text-base font-semibold text-[#0F172A]">Change Password</h2>
          </div>

          <form onSubmit={passwordForm.handleSubmit(onChangePassword)} className="space-y-4">
            <div>
              <label htmlFor="pw-current" className="block text-xs font-medium text-[#0F172A]">
                Current Password
              </label>
              <input
                id="pw-current"
                type="password"
                autoComplete="current-password"
                {...passwordForm.register('currentPassword')}
                className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
              />
              {passwordForm.formState.errors.currentPassword && (
                <p className="mt-1 text-xs text-[#DC2626]">
                  {passwordForm.formState.errors.currentPassword.message}
                </p>
              )}
            </div>

            <div>
              <label htmlFor="pw-new" className="block text-xs font-medium text-[#0F172A]">
                New Password
              </label>
              <input
                id="pw-new"
                type="password"
                autoComplete="new-password"
                {...passwordForm.register('newPassword')}
                className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
              />
              {passwordForm.formState.errors.newPassword && (
                <p className="mt-1 text-xs text-[#DC2626]">
                  {passwordForm.formState.errors.newPassword.message}
                </p>
              )}
            </div>

            <div>
              <label htmlFor="pw-confirm" className="block text-xs font-medium text-[#0F172A]">
                Confirm New Password
              </label>
              <input
                id="pw-confirm"
                type="password"
                autoComplete="new-password"
                {...passwordForm.register('confirmPassword')}
                className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
              />
              {passwordForm.formState.errors.confirmPassword && (
                <p className="mt-1 text-xs text-[#DC2626]">
                  {passwordForm.formState.errors.confirmPassword.message}
                </p>
              )}
            </div>

            <button
              type="submit"
              disabled={savingPassword}
              className="inline-flex items-center gap-2 rounded-lg border border-[#E2E8F0] bg-white px-4 py-2 text-xs font-semibold text-[#0F172A] hover:bg-slate-50 disabled:opacity-60"
            >
              {savingPassword && <Loader2 className="h-4 w-4 animate-spin" />}
              Update Password
            </button>
          </form>
        </section>
      </div>
    </div>
  );
}
