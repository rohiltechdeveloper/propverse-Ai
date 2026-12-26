import { useState } from 'react';
import { zodResolver } from '@hookform/resolvers/zod';
import { Bell, KeyRound, Loader2, ShieldCheck } from 'lucide-react';
import { useForm } from 'react-hook-form';
import { toast } from 'sonner';
import { z } from 'zod';
import { PageHeader } from '../../components/common/PageHeader';
import { ENV } from '../../config/env';
import { useAuth } from '../../context/useAuth';
import { managerService } from '../../services/managerService';

const passwordSchema = z
  .object({
    currentPassword: z.string().min(6, 'Enter current password.'),
    newPassword: z.string().min(8, 'Min 8 characters.').regex(/[A-Z]/, 'Include uppercase letter.').regex(/[0-9]/, 'Include a number.'),
    confirmPassword: z.string(),
  })
  .refine((v) => v.newPassword === v.confirmPassword, { path: ['confirmPassword'], message: 'Passwords do not match.' });

export function Settings() {
  const { user, updateUserState } = useAuth();
  const [prefs, setPrefs] = useState(user?.notificationPreferences || {});
  const [savingPw, setSavingPw] = useState(false);

  const form = useForm({ resolver: zodResolver(passwordSchema), defaultValues: { currentPassword: '', newPassword: '', confirmPassword: '' } });

  const togglePref = async (key) => {
    const next = { ...prefs, [key]: !prefs[key] };
    const saved = await managerService.updateNotificationPreferences(next);
    setPrefs(saved);
    updateUserState({ ...user, notificationPreferences: saved });
    toast.success('Notification preference saved');
  };

  const onSavePw = async (vals) => {
    setSavingPw(true);
    try {
      const res = await managerService.changePassword(vals);
      toast.success(res.message);
      form.reset();
    } catch (err) {
      toast.error(err?.message);
    } finally {
      setSavingPw(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader title="Manager Settings" subtitle="Notification alerts, password security, and operational account settings. Owner-only settings are excluded." />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-xs space-y-3">
          <h2 className="flex items-center gap-2 text-base font-semibold text-[#0F172A] border-b border-[#E2E8F0] pb-2"><Bell className="h-4 w-4 text-[#2563EB]" /> Notification Preferences</h2>
          {[
            ['newComplaintAlerts', 'New Tenant Complaints'],
            ['criticalEmergencyAlerts', 'Critical Tier 1 Emergencies'],
            ['aiAssessmentAlerts', 'AI Assessment Completed'],
            ['technicianUpdates', 'Technician Dispatch Updates'],
            ['repairVerificationAlerts', 'Repair Evidence & Verification'],
            ['ownerApprovalUpdates', 'Owner Approval Decisions'],
            ['predictiveMaintenanceAlerts', 'Predictive Maintenance Alerts'],
          ].map(([key, label]) => (
            <div key={key} className="flex items-center justify-between py-2 text-xs">
              <span className="font-medium text-[#0F172A]">{label}</span>
              <button type="button" role="switch" aria-checked={Boolean(prefs[key])} onClick={() => togglePref(key)} className={`relative inline-flex h-6 w-11 rounded-full transition-colors ${prefs[key] ? 'bg-[#2563EB]' : 'bg-slate-200'}`}>
                <span className={`inline-block h-5 w-5 transform rounded-full bg-white shadow transition-transform mt-0.5 ${prefs[key] ? 'translate-x-5' : 'translate-x-0.5'}`} />
              </button>
            </div>
          ))}
        </section>

        <div className="space-y-6">
          <section className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-xs space-y-3">
            <h2 className="flex items-center gap-2 text-base font-semibold text-[#0F172A] border-b border-[#E2E8F0] pb-2"><KeyRound className="h-4 w-4 text-[#2563EB]" /> Password & Security</h2>
            <form onSubmit={form.handleSubmit(onSavePw)} className="space-y-3 text-xs">
              <div><label className="font-medium">Current Password</label><input type="password" {...form.register('currentPassword')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" /></div>
              <div><label className="font-medium">New Password</label><input type="password" {...form.register('newPassword')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />{form.formState.errors.newPassword && <p className="text-[#DC2626] mt-0.5">{form.formState.errors.newPassword.message}</p>}</div>
              <div><label className="font-medium">Confirm Password</label><input type="password" {...form.register('confirmPassword')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />{form.formState.errors.confirmPassword && <p className="text-[#DC2626] mt-0.5">{form.formState.errors.confirmPassword.message}</p>}</div>
              <button type="submit" disabled={savingPw} className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-4 py-2 font-semibold text-white">
                {savingPw && <Loader2 className="h-4 w-4 animate-spin" />} Update Password
              </button>
            </form>
          </section>

          <section className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-xs text-xs space-y-2">
            <h2 className="flex items-center gap-2 text-base font-semibold text-[#0F172A]"><ShieldCheck className="h-4 w-4 text-[#2563EB]" /> Account Scope</h2>
            <p><strong>Role:</strong> Property Manager (<code>property_manager</code>)</p>
            <p><strong>Backend Mode:</strong> {ENV.API_BASE_URL}</p>
            <p className="text-[#64748B]">Owner-level approval thresholds and property ownership transfers are disabled in the Manager Portal.</p>
          </section>
        </div>
      </div>
    </div>
  );
}
