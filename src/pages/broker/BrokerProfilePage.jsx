import { Briefcase, LogOut, Mail, Phone, ShieldCheck } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { PageHeader } from '../../components/common/PageHeader';
import { useAuth } from '../../context/AuthContext';

export function BrokerProfilePage() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  return (
    <div className="space-y-6">
      <PageHeader
        title="My Broker Profile"
        subtitle="Account identity, brokerage affiliation, and workspace access."
      />

      <div className="rounded-2xl border border-[#E5E7EB] bg-white p-6 space-y-5 max-w-2xl">
        <div className="flex items-center gap-4">
          <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-[#0F2442] text-white">
            <Briefcase className="h-6 w-6 text-[#34D399]" />
          </div>
          <div>
            <p className="text-lg font-bold text-[#0F172A]">{user?.name || 'Broker Account'}</p>
            <p className="text-xs font-semibold text-[#059669] uppercase tracking-wide">
              {user?.role || 'broker'}
            </p>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2 text-xs">
          <div className="rounded-xl bg-[#FBF9FC] p-3 border border-[#E5E7EB]">
            <p className="flex items-center gap-1 text-[10px] font-bold uppercase text-[#64748B]">
              <Mail className="h-3 w-3" /> Email
            </p>
            <p className="mt-1 font-medium text-[#0F172A]">{user?.email || '—'}</p>
          </div>
          <div className="rounded-xl bg-[#FBF9FC] p-3 border border-[#E5E7EB]">
            <p className="flex items-center gap-1 text-[10px] font-bold uppercase text-[#64748B]">
              <Phone className="h-3 w-3" /> Phone
            </p>
            <p className="mt-1 font-medium text-[#0F172A]">{user?.phone || '—'}</p>
          </div>
          <div className="rounded-xl bg-[#FBF9FC] p-3 border border-[#E5E7EB]">
            <p className="flex items-center gap-1 text-[10px] font-bold uppercase text-[#64748B]">
              <ShieldCheck className="h-3 w-3" /> Account Status
            </p>
            <p className="mt-1 font-semibold text-[#059669]">Active</p>
          </div>
          <div className="rounded-xl bg-[#FBF9FC] p-3 border border-[#E5E7EB]">
            <p className="text-[10px] font-bold uppercase text-[#64748B]">User ID</p>
            <p className="mt-1 font-medium text-[#0F172A]">#{user?.id || '—'}</p>
          </div>
        </div>

        <div className="pt-2 border-t border-[#E5E7EB]">
          <button
            type="button"
            onClick={() => {
              logout();
              navigate('/login', { replace: true });
            }}
            className="inline-flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-2 text-xs font-semibold text-red-700 hover:bg-red-100"
          >
            <LogOut className="h-4 w-4" /> Sign Out of Broker Workspace
          </button>
        </div>
      </div>
    </div>
  );
}
