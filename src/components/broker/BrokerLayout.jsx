import { useState } from 'react';
import { Menu } from 'lucide-react';
import { Outlet, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { useAuth } from '../../context/AuthContext';
import { BrokerMobileBottomNav, BrokerSidebar } from './BrokerSidebar';

export function BrokerLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [mobileOpen, setMobileOpen] = useState(false);

  const handleLogout = () => {
    logout();
    toast.success('Signed out of Broker Workspace');
    navigate('/login', { replace: true });
  };

  return (
    <div className="flex min-h-screen bg-[#FBF9FC] text-[#0F172A]">
      <BrokerSidebar
        user={user}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
        onLogout={handleLogout}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-[#E5E7EB] bg-white px-4 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open broker menu"
              className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-[#E5E7EB] lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div>
              <p className="text-sm font-semibold text-[#0F172A]">Broker Workspace</p>
              <p className="hidden text-[11px] text-[#64748B] sm:block">
                Sales &amp; Rental Listings · Enquiries · Deal Pipeline
              </p>
            </div>
          </div>

          <span className="rounded-lg bg-emerald-50 border border-emerald-200 px-2.5 py-1 text-[11px] font-semibold text-[#006C4A]">
            Broker Panel
          </span>
        </header>

        <main className="flex-1 px-4 py-5 pb-24 sm:px-6 lg:pb-8">
          <div className="mx-auto max-w-7xl">
            <Outlet />
          </div>
        </main>
      </div>

      <BrokerMobileBottomNav onOpenMore={() => setMobileOpen(true)} />
    </div>
  );
}
