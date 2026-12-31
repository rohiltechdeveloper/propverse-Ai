import {
  Briefcase,
  Building2,
  Compass,
  Handshake,
  LayoutDashboard,
  LogOut,
  MessageSquare,
  Tag,
  Users,
  X,
} from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { cn } from '../../utils/formatters';

const BROKER_NAV_ITEMS = [
  { key: 'dashboard', label: 'Dashboard', path: '/broker/dashboard', icon: LayoutDashboard },
  { key: 'discover', label: 'Discover Properties', path: '/broker/discover', icon: Compass },
  { key: 'listings', label: 'My Assigned Listings', path: '/broker/listings', icon: Tag },
  { key: 'clients', label: 'My Clients', path: '/broker/clients', icon: Users },
  { key: 'enquiries', label: 'Enquiries & Viewings', path: '/broker/enquiries', icon: MessageSquare },
  { key: 'deals', label: 'Deal Pipeline', path: '/broker/deals', icon: Handshake },
];

function BrokerSidebarInner({ onNavigate, onLogout, showClose, onClose }) {
  return (
    <div className="flex h-full flex-col bg-[#0F2442] text-white border-r border-[#000E26]">
      <div className="flex h-16 items-center justify-between border-b border-white/10 px-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#059669] text-white shadow-sm">
            <Building2 className="h-5 w-5" />
          </div>
          <div className="leading-tight">
            <p className="text-sm font-bold tracking-tight text-white">
              PROPVERSE <span className="text-[#34D399]">AI</span>
            </p>
            <p className="text-[10px] font-medium text-emerald-300">Broker Workspace</p>
          </div>
        </div>
        {showClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close menu"
            className="rounded-md p-1.5 text-slate-300 hover:bg-white/10 lg:hidden"
          >
            <X className="h-5 w-5" />
          </button>
        )}
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4" aria-label="Broker navigation">
        {BROKER_NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.key}
              to={item.path}
              onClick={onNavigate}
              className={({ isActive }) =>
                cn(
                  'flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors',
                  isActive
                    ? 'bg-[#059669] text-white shadow-sm'
                    : 'text-slate-300 hover:bg-white/10 hover:text-white'
                )
              }
            >
              <Icon className="h-4 w-4 shrink-0" />
              <span className="truncate">{item.label}</span>
            </NavLink>
          );
        })}
      </nav>

      <div className="border-t border-white/10 p-3 space-y-2">
        <div className="flex items-center gap-2.5 rounded-lg border border-white/10 bg-[#000E26]/60 p-2.5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#059669] text-xs font-bold text-white">
            <Briefcase className="h-4 w-4" />
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs font-semibold text-white">Broker Account</p>
            <p className="truncate text-[11px] text-emerald-300">Sales & Leasing</p>
          </div>
        </div>
        <button
          type="button"
          onClick={onLogout}
          className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium text-slate-300 hover:bg-red-500/20 hover:text-red-200"
        >
          <LogOut className="h-4 w-4" />
          <span>Sign Out</span>
        </button>
      </div>
    </div>
  );
}

export function BrokerMobileBottomNav({ onOpenMore }) {
  const linkClass = ({ isActive }) =>
    cn(
      'flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-[10px] font-semibold transition-colors',
      isActive ? 'text-[#059669]' : 'text-[#64748B]'
    );

  return (
    <nav
      aria-label="Broker mobile bottom navigation"
      className="fixed inset-x-0 bottom-0 z-40 border-t border-[#E5E7EB] bg-white/95 backdrop-blur-md pb-safe lg:hidden"
    >
      <div className="mx-auto flex h-16 max-w-lg items-center justify-around px-2">
        <NavLink to="/broker/dashboard" className={linkClass}>
          <LayoutDashboard className="h-5 w-5" />
          <span>Home</span>
        </NavLink>
        <NavLink to="/broker/discover" className={linkClass}>
          <Compass className="h-5 w-5" />
          <span>Discover</span>
        </NavLink>
        <NavLink
          to="/broker/listings"
          className="flex flex-1 flex-col items-center justify-center -mt-4"
        >
          <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#0F2442] text-white shadow-lg ring-4 ring-[#FBF9FC]">
            <Tag className="h-5 w-5 text-[#34D399]" />
          </span>
          <span className="mt-0.5 text-[10px] font-semibold text-[#0F2442]">Listings</span>
        </NavLink>
        <NavLink to="/broker/deals" className={linkClass}>
          <Handshake className="h-5 w-5" />
          <span>Deals</span>
        </NavLink>
        <button
          type="button"
          onClick={onOpenMore}
          className="flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-[10px] font-semibold text-[#64748B]"
        >
          <Users className="h-5 w-5" />
          <span>More</span>
        </button>
      </div>
    </nav>
  );
}

export function BrokerSidebar({ mobileOpen, onCloseMobile, onLogout }) {
  return (
    <>
      <aside className="hidden w-64 shrink-0 lg:block">
        <div className="sticky top-0 h-screen">
          <BrokerSidebarInner onLogout={onLogout} />
        </div>
      </aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-[#000E26]/60 backdrop-blur-[1px]"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside className="relative z-10 h-full w-72 max-w-[85vw]">
            <BrokerSidebarInner
              showClose
              onClose={onCloseMobile}
              onNavigate={onCloseMobile}
              onLogout={() => {
                onCloseMobile();
                onLogout();
              }}
            />
          </aside>
        </div>
      )}
    </>
  );
}
