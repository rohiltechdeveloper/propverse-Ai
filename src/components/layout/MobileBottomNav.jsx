import { Building2, LayoutDashboard, Menu, Plus, Tag } from 'lucide-react';
import { NavLink } from 'react-router-dom';
import { cn } from '../../utils/formatters';

export function MobileBottomNav({ onOpenMore }) {
  const linkClass = ({ isActive }) =>
    cn(
      'flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-[10px] font-semibold transition-colors',
      isActive ? 'text-[#059669]' : 'text-[#64748B]'
    );

  return (
    <nav
      aria-label="Mobile bottom navigation"
      className="fixed inset-x-0 bottom-0 z-40 border-t border-[#E5E7EB] bg-white/95 backdrop-blur-md pb-safe lg:hidden"
    >
      <div className="mx-auto flex h-16 max-w-lg items-center justify-around px-2">
        <NavLink to="/owner/dashboard" className={linkClass}>
          <LayoutDashboard className="h-5 w-5" />
          <span>Home</span>
        </NavLink>

        <NavLink to="/owner/properties" end className={linkClass}>
          <Building2 className="h-5 w-5" />
          <span>Properties</span>
        </NavLink>

        <NavLink
          to="/owner/properties/new"
          className="flex flex-1 flex-col items-center justify-center -mt-4"
          aria-label="Add Property"
        >
          <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#0F2442] text-white shadow-lg ring-4 ring-[#FBF9FC] transition-transform active:scale-95">
            <Plus className="h-6 w-6 text-[#34D399]" />
          </span>
          <span className="mt-0.5 text-[10px] font-semibold text-[#0F2442]">Add</span>
        </NavLink>

        <NavLink to="/owner/listings" className={linkClass}>
          <Tag className="h-5 w-5" />
          <span>Listings</span>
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
