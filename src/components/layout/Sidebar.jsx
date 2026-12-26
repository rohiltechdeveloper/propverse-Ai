import {
  BarChart3,
  Bell,
  Building2,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  FileBadge2,
  LayoutDashboard,
  LogOut,
  MessageSquareWarning,
  Settings,
  Sparkles,
  UserCog,
  Wrench,
  X,
} from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { OWNER_NAV_ITEMS } from '../../constants/domain';
import { cn } from '../../utils/formatters';
import { PropverseLogo } from './PropverseLogo';

const ICON_MAP = {
  LayoutDashboard,
  Building2,
  UserCog,
  MessageSquareWarning,
  Sparkles,
  Wrench,
  CheckSquare,
  FileBadge2,
  BarChart3,
  Bell,
  Settings,
};

function SidebarNavContent({
  collapsed,
  pendingApprovalsCount,
  user,
  onNavigate,
  onLogout,
  onToggleCollapse,
  showCollapseControl,
  showMobileClose,
  onCloseMobile,
}) {
  return (
    <div className="flex h-full flex-col bg-white border-r border-[#E2E8F0]">
      <div
        className={cn(
          'flex h-16 items-center border-b border-[#E2E8F0] px-4',
          collapsed ? 'justify-center' : 'justify-between'
        )}
      >
        <PropverseLogo collapsed={collapsed} />
        {showCollapseControl && (
          <button
            type="button"
            onClick={onToggleCollapse}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className="hidden lg:inline-flex h-7 w-7 items-center justify-center rounded-md border border-[#E2E8F0] text-[#64748B] hover:bg-slate-50 hover:text-[#0F172A]"
          >
            {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
          </button>
        )}
        {showMobileClose && (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
            className="lg:hidden rounded-md p-1.5 text-[#64748B] hover:bg-slate-100 hover:text-[#0F172A]"
          >
            <X className="h-5 w-5" />
          </button>
        )}
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4" aria-label="Owner sidebar navigation">
        {OWNER_NAV_ITEMS.map((item) => {
          const Icon = ICON_MAP[item.icon] || LayoutDashboard;
          const showBadge = item.key === 'approvals' && pendingApprovalsCount > 0;
          return (
            <NavLink
              key={item.key}
              to={item.path}
              onClick={onNavigate}
              title={collapsed ? item.label : undefined}
              className={({ isActive }) =>
                cn(
                  'group flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors',
                  collapsed && 'justify-center px-2',
                  isActive
                    ? 'bg-[#2563EB]/10 text-[#2563EB]'
                    : 'text-[#64748B] hover:bg-slate-100/80 hover:text-[#0F172A]'
                )
              }
            >
              {({ isActive }) => (
                <>
                  <Icon
                    className={cn(
                      'h-4 w-4 shrink-0',
                      isActive ? 'text-[#2563EB]' : 'text-[#64748B] group-hover:text-[#0F172A]'
                    )}
                    aria-hidden="true"
                  />
                  {!collapsed && (
                    <span className="flex-1 truncate">{item.label}</span>
                  )}
                  {!collapsed && showBadge && (
                    <span className="inline-flex min-w-5 items-center justify-center rounded-md bg-amber-100 px-1.5 py-0.5 text-[11px] font-semibold text-amber-800">
                      {pendingApprovalsCount}
                    </span>
                  )}
                </>
              )}
            </NavLink>
          );
        })}
      </nav>

      <div className="border-t border-[#E2E8F0] p-3">
        <div
          className={cn(
            'flex items-center gap-2.5 rounded-lg bg-[#F8FAFC] p-2.5 border border-[#E2E8F0]',
            collapsed && 'justify-center p-2'
          )}
        >
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#2563EB] text-xs font-semibold text-white">
            {user?.avatarInitials || 'PO'}
          </div>
          {!collapsed && (
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-semibold text-[#0F172A]">
                {user?.name || 'Property Owner'}
              </p>
              <p className="truncate text-[11px] font-medium text-[#64748B]">
                Property Owner
              </p>
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={onLogout}
          title="Sign out"
          className={cn(
            'mt-2 flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium text-[#64748B] transition-colors hover:bg-red-50 hover:text-[#DC2626]',
            collapsed && 'justify-center px-2'
          )}
        >
          <LogOut className="h-4 w-4 shrink-0" aria-hidden="true" />
          {!collapsed && <span>Logout</span>}
        </button>
      </div>
    </div>
  );
}

export function Sidebar({
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  pendingApprovalsCount = 0,
  user,
  onLogout,
}) {
  return (
    <>
      {/* Desktop persistent collapsible sidebar */}
      <aside
        className={cn(
          'hidden lg:block lg:shrink-0 transition-[width] duration-200',
          collapsed ? 'w-[76px]' : 'w-64'
        )}
      >
        <div className="sticky top-0 h-screen">
          <SidebarNavContent
            collapsed={collapsed}
            pendingApprovalsCount={pendingApprovalsCount}
            user={user}
            onLogout={onLogout}
            onToggleCollapse={onToggleCollapse}
            showCollapseControl={!collapsed || true}
          />
        </div>
      </aside>

      {/* Mobile slide-over drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-900/50 backdrop-blur-[1px]"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside className="relative z-10 h-full w-72 max-w-[85vw]">
            <SidebarNavContent
              collapsed={false}
              pendingApprovalsCount={pendingApprovalsCount}
              user={user}
              onNavigate={onCloseMobile}
              onLogout={() => {
                onCloseMobile();
                onLogout();
              }}
              showMobileClose
              onCloseMobile={onCloseMobile}
            />
          </aside>
        </div>
      )}
    </>
  );
}
