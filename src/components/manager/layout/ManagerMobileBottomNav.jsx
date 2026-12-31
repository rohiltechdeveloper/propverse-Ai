import { Building2, LayoutDashboard, Menu, MessageSquareWarning, Wrench } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { cn } from '../../../utils/formatters';

export function ManagerMobileBottomNav({ onOpenMore, openComplaintsCount = 0 }) {
  const linkClass = ({ isActive }) =>
    cn(
      'relative flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-[10px] font-semibold transition-colors',
      isActive ? 'text-[#059669]' : 'text-[#64748B]'
    );

  return (
    <nav
      aria-label="Manager mobile bottom navigation"
      className="fixed inset-x-0 bottom-0 z-40 border-t border-[#E5E7EB] bg-white/95 backdrop-blur-md pb-safe lg:hidden"
    >
      <div className="mx-auto flex h-16 max-w-lg items-center justify-around px-2">
        <NavLink to="/manager/dashboard" className={linkClass}>
          <LayoutDashboard className="h-5 w-5" />
          <span>Home</span>
        </NavLink>

        <NavLink to="/manager/properties" className={linkClass}>
          <Building2 className="h-5 w-5" />
          <span>Properties</span>
        </NavLink>

        <NavLink
          to="/manager/complaints"
          className="relative flex flex-1 flex-col items-center justify-center -mt-4"
          aria-label="Complaints Inbox"
        >
          <span className="relative flex h-12 w-12 items-center justify-center rounded-2xl bg-[#0F2442] text-white shadow-lg ring-4 ring-[#FBF9FC] transition-transform active:scale-95">
            <MessageSquareWarning className="h-5 w-5 text-[#34D399]" />
            {openComplaintsCount > 0 && (
              <span className="absolute -right-1 -top-1 inline-flex min-w-5 items-center justify-center rounded-full bg-[#DC2626] px-1 text-[10px] font-bold text-white ring-2 ring-white">
                {openComplaintsCount}
              </span>
            )}
          </span>
          <span className="mt-0.5 text-[10px] font-semibold text-[#0F2442]">Issues</span>
        </NavLink>

        <NavLink to="/manager/repairs" className={linkClass}>
          <Wrench className="h-5 w-5" />
          <span>Repairs</span>
        </NavLink>

        <button
          type="button"
          onClick={onOpenMore}
          className="flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-[10px] font-semibold text-[#64748B] active:text-[#0F2442]"
        >
          <Menu className="h-5 w-5" />
          <span>More</span>
        </button>
      </div>
    </nav>
  );
}
