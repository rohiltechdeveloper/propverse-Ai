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

function BrandMark({ collapsed }) {
  return (
    <div className="flex items-center gap-2.5">
      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#059669] text-white shadow-sm">
        <Building2 className="h-5 w-5" />
      </div>
      {!collapsed && (
        <div className="leading-tight">
          <p className="text-sm font-bold tracking-tight text-white">
            PROPVERSE <span className="text-[#34D399]">AI</span>
          </p>
          <p className="text-[10px] font-medium text-emerald-300">Property Manager</p>
        </div>
      )}
    </div>
  );
}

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
    <div className="flex h-full flex-col border-r border-[#000E26] bg-[#0F2442] text-white">
      <div
        className={cn(
          'flex h-16 shrink-0 items-center border-b border-white/10 px-4',
          collapsed ? 'justify-center' : 'justify-between'
        )}
      >
        <BrandMark collapsed={collapsed} />
        {!showMobileClose && (
          <button
            type="button"
            onClick={onToggleCollapse}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            className="hidden lg:inline-flex h-7 w-7 items-center justify-center rounded-md border border-white/15 text-slate-300 hover:bg-white/10 hover:text-white"
          >
            {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
          </button>
        )}
        {showMobileClose && (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
            className="rounded-md p-1.5 text-slate-300 hover:bg-white/10 lg:hidden"
          >
            <X className="h-5 w-5" />
          </button>
        )}
      </div>

      <nav className="flex-1 overflow-y-auto px-3 py-3 space-y-4" aria-label="Manager sidebar navigation">
        {MANAGER_NAV_SECTIONS.map((section) => (
          <div key={section.heading}>
            {!collapsed && (
              <p className="mb-1.5 px-2.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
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
                          ? 'bg-[#059669] text-white shadow-sm'
                          : 'text-slate-300 hover:bg-white/10 hover:text-white'
                      )
                    }
                  >
                    {({ isActive }) => (
                      <>
                        <Icon
                          className={cn(
                            'h-4 w-4 shrink-0',
                            isActive ? 'text-white' : 'text-slate-300 group-hover:text-white'
                          )}
                          aria-hidden="true"
                        />
                        {!collapsed && <span className="flex-1 truncate">{item.label}</span>}
                        {!collapsed && badgeCount > 0 && (
                          <span
                            className={cn(
                              'inline-flex min-w-5 items-center justify-center rounded-md px-1.5 py-0.5 text-[10px] font-bold',
                              item.key === 'complaints'
                                ? 'bg-red-500 text-white'
                                : 'bg-amber-400 text-[#000E26]'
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

      <div className="border-t border-white/10 p-3">
        <div
          className={cn(
            'flex items-center gap-2.5 rounded-lg border border-white/10 bg-[#000E26]/60 p-2',
            collapsed && 'justify-center'
          )}
        >
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[#059669] text-xs font-bold text-white">
            {user?.avatarInitials || 'PM'}
          </div>
          {!collapsed && (
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-semibold text-white">{user?.name || 'Property Manager'}</p>
              <p className="truncate text-[11px] text-emerald-300">Property Manager</p>
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={onLogout}
          title="Logout"
          className={cn(
            'mt-2 flex w-full items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-red-500/20 hover:text-red-200',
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
            className="fixed inset-0 bg-[#000E26]/60 backdrop-blur-[1px]"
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
