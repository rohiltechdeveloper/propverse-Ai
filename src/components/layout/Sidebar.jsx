import {
  BarChart3,
  Bell,
  Briefcase,
  Building2,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  FileBadge2,
  Handshake,
  LayoutDashboard,
  LogOut,
  MessageSquareWarning,
  PlusCircle,
  Settings,
  Sparkles,
  Tag,
  UserCog,
  Wrench,
  X,
} from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { OWNER_NAV_ITEMS } from '../../constants/domain';
import { cn } from '../../utils/formatters';

const ICON_MAP = {
  LayoutDashboard,
  Building2,
  PlusCircle,
  Tag,
  Handshake,
  Briefcase,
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
          <p className="text-[10px] font-medium text-slate-300">Owner Portal</p>
        </div>
      )}
    </div>
  );
}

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
    <div className="flex h-full flex-col bg-[#0F2442] text-white border-r border-[#000E26]">
      <div
        className={cn(
          'flex h-16 items-center border-b border-white/10 px-4',
          collapsed ? 'justify-center' : 'justify-between'
        )}
      >
        <BrandMark collapsed={collapsed} />
        {showCollapseControl && (
          <button
            type="button"
            onClick={onToggleCollapse}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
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
            className="lg:hidden rounded-md p-1.5 text-slate-300 hover:bg-white/10 hover:text-white"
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
              end={item.path === '/owner/properties'}
              onClick={onNavigate}
              title={collapsed ? item.label : undefined}
              className={({ isActive }) =>
                cn(
                  'group flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-colors',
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
                  {!collapsed && showBadge && (
                    <span className="inline-flex min-w-5 items-center justify-center rounded-md bg-amber-400 px-1.5 py-0.5 text-[11px] font-bold text-[#000E26]">
                      {pendingApprovalsCount}
                    </span>
                  )}
                </>
              )}
            </NavLink>
          );
        })}
      </nav>

      <div className="border-t border-white/10 p-3">
        <div
          className={cn(
            'flex items-center gap-2.5 rounded-lg bg-[#000E26]/60 p-2.5 border border-white/10',
            collapsed && 'justify-center p-2'
          )}
        >
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#059669] text-xs font-bold text-white">
            {user?.avatarInitials || 'PO'}
          </div>
          {!collapsed && (
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-semibold text-white">
                {user?.name || 'Property Owner'}
              </p>
              <p className="truncate text-[11px] font-medium text-emerald-300">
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
            'mt-2 flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium text-slate-300 transition-colors hover:bg-red-500/20 hover:text-red-200',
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
            showCollapseControl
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
