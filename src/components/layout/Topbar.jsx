import { useEffect, useMemo, useRef, useState } from 'react';
import { Calendar, ChevronRight, Menu, Search, X } from 'lucide-react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { NotificationDropdown } from './NotificationDropdown';
import { UserProfileMenu } from './UserProfileMenu';

function resolveRouteMeta(pathname) {
  if (pathname === '/owner/properties/new') {
    return {
      title: 'Add Property',
      crumbs: [
        { label: 'Owner Portal', to: '/owner/dashboard' },
        { label: 'My Properties', to: '/owner/properties' },
        { label: 'Add Property' },
      ],
    };
  }
  if (pathname.startsWith('/owner/properties/')) {
    const id = pathname.split('/')[3];
    return {
      title: 'Property Details',
      crumbs: [
        { label: 'Owner Portal', to: '/owner/dashboard' },
        { label: 'My Properties', to: '/owner/properties' },
        { label: decodeURIComponent(id || 'Details') },
      ],
    };
  }
  if (pathname.startsWith('/owner/complaints/')) {
    const id = pathname.split('/')[3];
    return {
      title: 'Complaint Detail',
      crumbs: [
        { label: 'Owner Portal', to: '/owner/dashboard' },
        { label: 'Complaints', to: '/owner/complaints' },
        { label: decodeURIComponent(id || 'Details') },
      ],
    };
  }
  if (pathname.startsWith('/owner/repairs/')) {
    const id = pathname.split('/')[3];
    return {
      title: 'Repair Job Detail',
      crumbs: [
        { label: 'Owner Portal', to: '/owner/dashboard' },
        { label: 'Repairs & Technicians', to: '/owner/repairs' },
        { label: decodeURIComponent(id || 'Details') },
      ],
    };
  }

  const staticMap = {
    '/owner/dashboard': 'Owner Dashboard',
    '/owner/properties': 'My Properties',
    '/owner/properties/new': 'Add Property',
    '/owner/listings': 'Property Listings',
    '/owner/enquiries': 'Enquiries & Offers',
    '/owner/brokers': 'Broker Management',
    '/owner/managers': 'Property Manager Management',
    '/owner/complaints': 'Maintenance & Complaint Monitoring',
    '/owner/ai-insights': 'AI Maintenance Insights',
    '/owner/repairs': 'Repairs & Status',
    '/owner/approvals': 'Approvals',
    '/owner/property-passport': 'Property Passport',
    '/owner/reports': 'Reports & Analytics',
    '/owner/notifications': 'Notifications',
    '/owner/settings': 'Settings & Profile',
  };

  const title = staticMap[pathname] || 'Owner Portal';
  return {
    title,
    crumbs: [
      { label: 'Owner Portal', to: '/owner/dashboard' },
      { label: title },
    ],
  };
}

export function Topbar({
  onOpenMobileMenu,
  user,
  onLogout,
  notifications,
  onMarkNotificationRead,
  onMarkAllNotificationsRead,
  searchIndex = [],
}) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const searchRef = useRef(null);

  const routeMeta = useMemo(() => resolveRouteMeta(pathname), [pathname]);

  const formattedDate = useMemo(() => {
    return new Intl.DateTimeFormat('en-AE', {
      weekday: 'short',
      day: 'numeric',
      month: 'short',
      year: 'numeric',
    }).format(new Date());
  }, []);

  const searchResults = useMemo(() => {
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
    const handleOutside = (e) => {
      if (searchRef.current && !searchRef.current.contains(e.target)) {
        setSearchOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, []);

  const handleSelectResult = (item) => {
    setQuery('');
    setSearchOpen(false);
    navigate(item.route);
  };

  const handleSearchSubmit = (e) => {
    e.preventDefault();
    if (searchResults.length > 0) {
      handleSelectResult(searchResults[0]);
    } else if (query.trim()) {
      setSearchOpen(false);
      navigate(`/owner/complaints?search=${encodeURIComponent(query.trim())}`);
    }
  };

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
            {routeMeta.crumbs.map((crumb, idx) => (
              <span key={crumb.label} className="inline-flex items-center gap-1">
                {idx > 0 && <ChevronRight className="h-3 w-3 text-[#94A3B8]" />}
                {crumb.to ? (
                  <Link to={crumb.to} className="hover:text-[#2563EB]">
                    {crumb.label}
                  </Link>
                ) : (
                  <span className="truncate font-medium text-[#0F172A]">{crumb.label}</span>
                )}
              </span>
            ))}
          </nav>
          <p className="truncate text-sm font-semibold text-[#0F172A] sm:hidden">
            {routeMeta.title}
          </p>
        </div>
      </div>

      <div className="flex items-center gap-2.5 sm:gap-3">
        <div ref={searchRef} className="relative hidden md:block w-64 lg:w-72">
          <form onSubmit={handleSearchSubmit}>
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]"
              aria-hidden="true"
            />
            <input
              type="text"
              value={query}
              onFocus={() => setSearchOpen(true)}
              onChange={(e) => {
                setQuery(e.target.value);
                setSearchOpen(true);
              }}
              placeholder="Search properties, complaints, jobs..."
              aria-label="Global portal search"
              className="h-9 w-full rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] pl-9 pr-8 text-xs text-[#0F172A] placeholder:text-[#94A3B8] focus:border-[#2563EB] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                aria-label="Clear search query"
                className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-[#64748B] hover:text-[#0F172A]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </form>

          {searchOpen && query.trim() && (
            <div className="absolute right-0 z-40 mt-2 w-80 rounded-xl border border-[#E2E8F0] bg-white p-1.5 shadow-lg">
              {searchResults.length === 0 ? (
                <div className="px-3 py-4 text-center text-xs text-[#64748B]">
                  No quick matches for &ldquo;{query}&rdquo;. Press Enter to search complaints.
                </div>
              ) : (
                searchResults.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => handleSelectResult(item)}
                    className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2 text-left hover:bg-slate-50"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-xs font-semibold text-[#0F172A]">
                        {item.title}
                      </p>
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
          <Calendar className="h-3.5 w-3.5" aria-hidden="true" />
          <span>{formattedDate}</span>
        </div>

        <NotificationDropdown
          notifications={notifications}
          onMarkRead={onMarkNotificationRead}
          onMarkAllRead={onMarkAllNotificationsRead}
        />

        <UserProfileMenu user={user} onLogout={onLogout} />
      </div>
    </header>
  );
}
