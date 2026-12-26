import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Bell,
  Calendar,
  CheckCheck,
  ChevronDown,
  ChevronRight,
  LogOut,
  Menu,
  Search,
  Settings,
  UserCircle,
  X,
} from 'lucide-react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { cn, formatRelativeTime } from '../../../utils/formatters';

function resolveMeta(pathname) {
  if (pathname.startsWith('/manager/properties/')) {
    return { title: 'Property Details', crumbs: [{ label: 'Manager', to: '/manager/dashboard' }, { label: 'My Properties', to: '/manager/properties' }, { label: 'Details' }] };
  }
  if (pathname.startsWith('/manager/complaints/')) {
    const id = pathname.split('/')[3];
    return { title: 'Complaint Details', crumbs: [{ label: 'Manager', to: '/manager/dashboard' }, { label: 'Complaints', to: '/manager/complaints' }, { label: id || 'Details' }] };
  }
  if (pathname.startsWith('/manager/repairs/')) {
    const id = pathname.split('/')[3];
    return { title: 'Repair Details', crumbs: [{ label: 'Manager', to: '/manager/dashboard' }, { label: 'Repair Tracking', to: '/manager/repairs' }, { label: id || 'Details' }] };
  }
  const map = {
    '/manager/dashboard': 'Dashboard',
    '/manager/properties': 'My Properties',
    '/manager/units': 'Units Management',
    '/manager/tenants': 'Tenants',
    '/manager/complaints': 'Complaints Inbox',
    '/manager/ai-assessment': 'AI Assessment Workspace',
    '/manager/technicians': 'Technicians',
    '/manager/repairs': 'Repair Tracking',
    '/manager/approvals': 'Owner Approvals',
    '/manager/property-passport': 'Property Passport',
    '/manager/ai-insights': 'AI Insights',
    '/manager/reports': 'Reports & Analytics',
    '/manager/notifications': 'Notifications',
    '/manager/settings': 'Settings',
    '/manager/profile': 'My Profile',
  };
  const title = map[pathname] || 'Property Manager';
  return { title, crumbs: [{ label: 'Manager', to: '/manager/dashboard' }, { label: title }] };
}

export function ManagerTopbar({
  onOpenMobileMenu,
  user,
  onLogout,
  notifications = [],
  onMarkRead,
  onMarkAllRead,
  searchIndex = [],
}) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);

  const searchRef = useRef(null);
  const notifRef = useRef(null);
  const profileRef = useRef(null);

  const meta = useMemo(() => resolveMeta(pathname), [pathname]);
  const unreadCount = notifications.filter((n) => !n.read).length;

  const formattedDate = useMemo(
    () =>
      new Intl.DateTimeFormat('en-AE', {
        weekday: 'short',
        day: 'numeric',
        month: 'short',
        year: 'numeric',
      }).format(new Date()),
    []
  );

  const results = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    return searchIndex
      .filter(
        (item) =>
          item.title.toLowerCase().includes(q) ||
          item.subtitle.toLowerCase().includes(q) ||
          item.category.toLowerCase().includes(q)
      )
      .slice(0, 7);
  }, [query, searchIndex]);

  useEffect(() => {
    const onOutside = (e) => {
      if (searchRef.current && !searchRef.current.contains(e.target)) setSearchOpen(false);
      if (notifRef.current && !notifRef.current.contains(e.target)) setNotifOpen(false);
      if (profileRef.current && !profileRef.current.contains(e.target)) setProfileOpen(false);
    };
    const onEsc = (e) => {
      if (e.key === 'Escape') {
        setSearchOpen(false);
        setNotifOpen(false);
        setProfileOpen(false);
      }
    };
    document.addEventListener('mousedown', onOutside);
    document.addEventListener('keydown', onEsc);
    return () => {
      document.removeEventListener('mousedown', onOutside);
      document.removeEventListener('keydown', onEsc);
    };
  }, []);

  return (
    <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-[#E2E8F0] bg-white px-4 sm:px-6">
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-[#E2E8F0] text-[#0F172A] hover:bg-slate-50 lg:hidden"
        >
          <Menu className="h-5 w-5" />
        </button>

        <div className="min-w-0">
          <nav aria-label="Breadcrumb" className="hidden sm:flex items-center gap-1 text-xs text-[#64748B]">
            {meta.crumbs.map((c, idx) => (
              <span key={c.label} className="inline-flex items-center gap-1">
                {idx > 0 && <ChevronRight className="h-3 w-3 text-[#94A3B8]" />}
                {c.to ? (
                  <Link to={c.to} className="hover:text-[#2563EB]">{c.label}</Link>
                ) : (
                  <span className="font-medium text-[#0F172A]">{c.label}</span>
                )}
              </span>
            ))}
          </nav>
          <p className="truncate text-sm font-semibold text-[#0F172A] sm:hidden">{meta.title}</p>
        </div>
      </div>

      <div className="flex items-center gap-2 sm:gap-2.5">
        <div ref={searchRef} className="relative hidden md:block w-60 lg:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]" />
          <input
            type="text"
            value={query}
            onFocus={() => setSearchOpen(true)}
            onChange={(e) => {
              setQuery(e.target.value);
              setSearchOpen(true);
            }}
            placeholder="Search properties, complaints, units..."
            aria-label="Global manager search"
            className="h-9 w-full rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] pl-9 pr-8 text-xs text-[#0F172A] focus:border-[#2563EB] focus:bg-white focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery('')}
              aria-label="Clear search"
              className="absolute right-2 top-1/2 -translate-y-1/2 text-[#64748B] hover:text-[#0F172A]"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
          {searchOpen && query.trim() && (
            <div className="absolute right-0 z-40 mt-2 w-80 rounded-xl border border-[#E2E8F0] bg-white p-1.5 shadow-lg">
              {results.length === 0 ? (
                <p className="px-3 py-4 text-center text-xs text-[#64748B]">No matching records.</p>
              ) : (
                results.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      setQuery('');
                      setSearchOpen(false);
                      navigate(item.route);
                    }}
                    className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left hover:bg-slate-50"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-xs font-semibold text-[#0F172A]">{item.title}</p>
                      <p className="truncate text-[11px] text-[#64748B]">{item.subtitle}</p>
                    </div>
                    <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-[#64748B]">
                      {item.category}
                    </span>
                  </button>
                ))
              )}
            </div>
          )}
        </div>

        <div className="hidden xl:flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-2.5 py-1.5 text-xs font-medium text-[#64748B]">
          <Calendar className="h-3.5 w-3.5" />
          <span>{formattedDate}</span>
        </div>

        {/* Notifications */}
        <div ref={notifRef} className="relative">
          <button
            type="button"
            onClick={() => setNotifOpen((p) => !p)}
            aria-label={`Notifications (${unreadCount} unread)`}
            className="relative flex h-9 w-9 items-center justify-center rounded-lg border border-[#E2E8F0] bg-white text-[#64748B] hover:bg-slate-50"
          >
            <Bell className="h-4 w-4" />
            {unreadCount > 0 && (
              <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-[#DC2626] px-1 text-[10px] font-semibold text-white">
                {unreadCount}
              </span>
            )}
          </button>
          {notifOpen && (
            <div className="absolute right-0 z-40 mt-2 w-80 max-w-[calc(100vw-2rem)] sm:w-96 rounded-xl border border-[#E2E8F0] bg-white shadow-lg">
              <div className="flex items-center justify-between border-b border-[#E2E8F0] px-4 py-3">
                <p className="text-sm font-semibold text-[#0F172A]">Operations Alerts</p>
                {unreadCount > 0 && (
                  <button type="button" onClick={onMarkAllRead} className="inline-flex items-center gap-1 text-xs font-medium text-[#2563EB]">
                    <CheckCheck className="h-3.5 w-3.5" /> Mark all
                  </button>
                )}
              </div>
              <div className="max-h-72 divide-y divide-[#E2E8F0] overflow-y-auto">
                {notifications.slice(0, 6).map((n) => (
                  <button
                    key={n.id}
                    type="button"
                    onClick={() => {
                      if (!n.read) onMarkRead?.(n.id);
                      setNotifOpen(false);
                      if (n.route) navigate(n.route);
                    }}
                    className={cn('flex w-full items-start gap-2.5 px-4 py-3 text-left hover:bg-slate-50', !n.read && 'bg-blue-50/40')}
                  >
                    <span className={cn('mt-1.5 h-2 w-2 shrink-0 rounded-full', n.type === 'critical' ? 'bg-[#DC2626]' : n.type === 'ai' ? 'bg-[#2563EB]' : 'bg-[#F59E0B]')} />
                    <div className="min-w-0 flex-1">
                      <div className="flex justify-between gap-2">
                        <p className="truncate text-xs font-semibold text-[#0F172A]">{n.title}</p>
                        <span className="shrink-0 text-[10px] text-[#64748B]">{formatRelativeTime(n.timestamp)}</span>
                      </div>
                      <p className="mt-0.5 text-xs text-[#64748B]">{n.message}</p>
                    </div>
                  </button>
                ))}
              </div>
              <div className="border-t border-[#E2E8F0] px-4 py-2 text-center">
                <button
                  type="button"
                  onClick={() => {
                    setNotifOpen(false);
                    navigate('/manager/notifications');
                  }}
                  className="text-xs font-semibold text-[#2563EB] hover:underline"
                >
                  View all notifications
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Profile */}
        <div ref={profileRef} className="relative">
          <button
            type="button"
            onClick={() => setProfileOpen((p) => !p)}
            aria-label="Manager profile menu"
            className="flex items-center gap-2 rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 hover:bg-slate-50"
          >
            <span className="flex h-6 w-6 items-center justify-center rounded-md bg-[#2563EB] text-[11px] font-semibold text-white">
              {user?.avatarInitials || 'PM'}
            </span>
            <span className="hidden md:block text-xs font-semibold text-[#0F172A]">{user?.name}</span>
            <ChevronDown className="h-3.5 w-3.5 text-[#64748B]" />
          </button>
          {profileOpen && (
            <div className="absolute right-0 z-40 mt-2 w-60 max-w-[calc(100vw-2rem)] rounded-xl border border-[#E2E8F0] bg-white p-2 shadow-lg">
              <div className="border-b border-[#E2E8F0] px-3 py-2">
                <p className="text-xs font-semibold text-[#0F172A]">{user?.name}</p>
                <p className="truncate text-[11px] text-[#64748B]">{user?.email}</p>
              </div>
              <div className="py-1">
                <button type="button" onClick={() => { setProfileOpen(false); navigate('/manager/profile'); }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium text-[#0F172A] hover:bg-slate-50">
                  <UserCircle className="h-4 w-4 text-[#64748B]" /> My Profile
                </button>
                <button type="button" onClick={() => { setProfileOpen(false); navigate('/manager/settings'); }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium text-[#0F172A] hover:bg-slate-50">
                  <Settings className="h-4 w-4 text-[#64748B]" /> Settings
                </button>
              </div>
              <div className="border-t border-[#E2E8F0] pt-1">
                <button type="button" onClick={() => { setProfileOpen(false); onLogout?.(); }} className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-xs font-medium text-[#DC2626] hover:bg-red-50">
                  <LogOut className="h-4 w-4" /> Logout
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
