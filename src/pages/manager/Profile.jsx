import { useState } from 'react';
import { zodResolver } from '@hookform/resolvers/zod';
import { Save } from 'lucide-react';
import { useForm } from 'react-hook-form';
import { Link } from 'react-router-dom';
import { toast } from 'sonner';
import { z } from 'zod';
import { PageHeader } from '../../components/common/PageHeader';
import { StatusBadge } from '../../components/common/StatusBadge';
import { useAuth } from '../../context/useAuth';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerPropertyService } from '../../services/managerPropertyService';
import { managerService } from '../../services/managerService';

const profileSchema = z.object({
  name: z.string().trim().min(2),
  email: z.string().trim().email(),
  phone: z.string().trim().min(7),
  companyName: z.string().trim().min(2),
  bio: z.string().trim().max(400).optional(),
});

export function Profile() {
  const { user, updateUserState } = useAuth();
  const { data: properties } = useAsyncData(() => managerPropertyService.getAssignedProperties(), []);
  const [saving, setSaving] = useState(false);

  const form = useForm({
    resolver: zodResolver(profileSchema),
    defaultValues: {
      name: user?.name || '',
      email: user?.email || '',
      phone: user?.phone || '',
      companyName: user?.companyName || '',
      bio: user?.bio || '',
    },
  });

  const onSave = async (vals) => {
    setSaving(true);
    try {
      const updated = await managerService.updateProfile(vals);
      updateUserState(updated);
      toast.success('Profile updated');
    } catch (err) {
      toast.error(err?.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader title="My Profile" subtitle="Manage your Property Manager contact profile and review assigned property summary." />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-xs lg:col-span-7 space-y-4">
          <div className="flex items-center gap-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-[#2563EB] text-sm font-bold text-white">{user?.avatarInitials || 'PM'}</div>
            <div><h2 className="text-base font-semibold text-[#0F172A]">{user?.name}</h2><p className="text-xs text-[#64748B]">{user?.certificationId || 'Certified Manager'} · <StatusBadge status={user?.status || 'Active'} /></p></div>
          </div>
          <form onSubmit={form.handleSubmit(onSave)} className="space-y-3 text-xs">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div><label className="font-medium">Full Name</label><input type="text" {...form.register('name')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" /></div>
              <div><label className="font-medium">Email</label><input type="email" {...form.register('email')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" /></div>
              <div><label className="font-medium">Phone</label><input type="text" {...form.register('phone')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" /></div>
              <div><label className="font-medium">Company</label><input type="text" {...form.register('companyName')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" /></div>
            </div>
            <div><label className="font-medium">Bio / Coverage Note</label><textarea rows={3} {...form.register('bio')} className="mt-1 w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" /></div>
            <button type="submit" disabled={saving} className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-4 py-2 font-semibold text-white"><Save className="h-4 w-4" /> Save Profile</button>
          </form>
        </section>

        <section className="rounded-xl border border-[#E2E8F0] bg-white p-6 shadow-xs lg:col-span-5 space-y-3">
          <h2 className="text-base font-semibold text-[#0F172A]">Assigned Properties Summary ({(properties || []).length})</h2>
          <div className="divide-y divide-[#E2E8F0]">
            {(properties || []).map((p) => (
              <Link key={p.id} to={`/manager/properties/${p.id}`} className="block py-2.5 text-xs hover:bg-slate-50 px-1 rounded">
                <p className="font-semibold text-[#0F172A]">{p.name}</p>
                <p className="text-[#64748B]">Owner: {p.ownerName} · {p.occupiedUnits}/{p.totalUnits} occupied</p>
              </Link>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
