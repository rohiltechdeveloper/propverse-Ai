import {
  BarChart3,
  Bell,
  Bot,
  Building2,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  DoorOpen,
  FileBadge2,
  HardHat,
  LayoutDashboard,
  LogOut,
  MessageSquareWarning,
  Settings,
  Sparkles,
  UserCircle,
  Users,
  Wrench,
  X,
} from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { MANAGER_NAV_SECTIONS } from '../../../constants/domain';
import { cn } from '../../../utils/formatters';
import { PropverseLogo } from './PropverseLogo';

const ICON_MAP = {
  LayoutDashboard,
  Building2,
  DoorOpen,
  Users,
  MessageSquareWarning,
  Bot,
  HardHat,
  Wrench,
  CheckSquare,
  FileBadge2,
  Sparkles,
  BarChart3,
  Bell,
  Settings,
  UserCircle,
};

function SidebarInner({
  collapsed,
  onToggleCollapse,
  showMobileClose,
  onCloseMobile,
  onNavigate,
  badges = {},
  user,
  onLogout,
}) {
  return (
    <div className="flex h-full flex-col border-r border-[#E2E8F0] bg-white">
      <div
        className={cn(
          'flex h-16 shrink-0 items-center border-b border-[#E2E8F0] px-4',
          collapsed ? 'justify-center' : 'justify-between'
        )}
      >
        <PropverseLogo collapsed={collapsed} />
        {!showMobileClose && (
          <button
            type="button"
            onClick={onToggleCollapse}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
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
            className="rounded-md p-1.5 text-[#64748B] hover:bg-slate-100 lg:hidden"
          >
            <X className="h-5 w-5" />
          </button>
        )}
      </div>

      {!collapsed && (
        <div className="border-b border-[#E2E8F0] bg-[#F8FAFC] px-4 py-2">
          <span className="inline-flex items-center rounded bg-blue-50 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-[#2563EB]">
            PROPERTY MANAGER
          </span>
        </div>
      )}

      <nav className="flex-1 overflow-y-auto px-3 py-3 space-y-4" aria-label="Manager sidebar navigation">
        {MANAGER_NAV_SECTIONS.map((section) => (
          <div key={section.heading}>
            {!collapsed && (
              <p className="mb-1.5 px-2.5 text-[10px] font-semibold uppercase tracking-wider text-[#94A3B8]">
                {section.heading}
              </p>
            )}
            <div className="space-y-0.5">
              {section.items.map((item) => {
                const Icon = ICON_MAP[item.icon] || LayoutDashboard;
                const badgeCount = badges[item.key] || 0;
                return (
                  <NavLink
                    key={item.key}
                    to={item.path}
                    onClick={onNavigate}
                    title={collapsed ? item.label : undefined}
                    className={({ isActive }) =>
                      cn(
                        'group flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors',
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
                        {!collapsed && <span className="flex-1 truncate">{item.label}</span>}
                        {!collapsed && badgeCount > 0 && (
                          <span
                            className={cn(
                              'inline-flex min-w-5 items-center justify-center rounded-md px-1.5 py-0.5 text-[10px] font-semibold',
                              item.key === 'complaints'
                                ? 'bg-red-50 text-[#DC2626]'
                                : 'bg-blue-50 text-[#2563EB]'
                            )}
                          >
                            {badgeCount}
                          </span>
                        )}
                      </>
                    )}
                  </NavLink>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      <div className="border-t border-[#E2E8F0] p-3">
        <div
          className={cn(
            'flex items-center gap-2.5 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-2',
            collapsed && 'justify-center'
          )}
        >
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#2563EB] text-xs font-semibold text-white">
            {user?.avatarInitials || 'PM'}
          </div>
          {!collapsed && (
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-semibold text-[#0F172A]">{user?.name || 'Alex Morgan'}</p>
              <p className="truncate text-[11px] text-[#64748B]">Property Manager</p>
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={onLogout}
          title="Logout"
          className={cn(
            'mt-2 flex w-full items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-medium text-[#64748B] hover:bg-red-50 hover:text-[#DC2626]',
            collapsed && 'justify-center px-2'
          )}
        >
          <LogOut className="h-4 w-4 shrink-0" />
          {!collapsed && <span>Logout</span>}
        </button>
      </div>
    </div>
  );
}

export function ManagerSidebar({
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  badges,
  user,
  onLogout,
}) {
  return (
    <>
      <aside
        className={cn(
          'hidden lg:block lg:shrink-0 transition-[width] duration-200',
          collapsed ? 'w-[74px]' : 'w-64'
        )}
      >
        <div className="sticky top-0 h-screen">
          <SidebarInner
            collapsed={collapsed}
            onToggleCollapse={onToggleCollapse}
            badges={badges}
            user={user}
            onLogout={onLogout}
          />
        </div>
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-900/50 backdrop-blur-[1px]"
            onClick={onCloseMobile}
            aria-hidden="true"
          />
          <aside className="relative z-10 h-full w-72 max-w-[85vw]">
            <SidebarInner
              collapsed={false}
              showMobileClose
              onCloseMobile={onCloseMobile}
              onNavigate={onCloseMobile}
              badges={badges}
              user={user}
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
