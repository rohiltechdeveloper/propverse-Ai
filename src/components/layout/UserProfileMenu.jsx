import { useEffect, useRef, useState } from 'react';
import { Building2, ChevronDown, LogOut, Settings, ShieldCheck } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

export function UserProfileMenu({ user, onLogout }) {
  const [open, setOpen] = useState(false);
  const menuRef = useRef(null);
  const navigate = useNavigate();

  useEffect(() => {
    const handleOutside = (e) => {
      if (menuRef.current && !menuRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    const handleEscape = (e) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('keydown', handleEscape);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('keydown', handleEscape);
    };
  }, []);

  const go = (path) => {
    setOpen(false);
    navigate(path);
  };

  return (
    <div ref={menuRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-label="Owner profile menu"
        className="flex items-center gap-2 rounded-lg border border-[#E2E8F0] bg-white px-2.5 py-1.5 hover:bg-slate-50"
      >
        <span className="flex h-6 w-6 items-center justify-center rounded-md bg-[#2563EB] text-[11px] font-semibold text-white">
          {user?.avatarInitials || 'PO'}
        </span>
        <span className="hidden md:block text-left">
          <span className="block max-w-28 truncate text-xs font-semibold text-[#0F172A]">
            {user?.name || 'Property Owner'}
          </span>
        </span>
        <ChevronDown className="h-3.5 w-3.5 text-[#64748B]" />
      </button>

      {open && (
        <div
          role="menu"
          className="absolute right-0 z-40 mt-2 w-64 max-w-[calc(100vw-2rem)] rounded-xl border border-[#E2E8F0] bg-white p-2 shadow-lg"
        >
          <div className="border-b border-[#E2E8F0] px-3 py-2.5">
            <p className="truncate text-sm font-semibold text-[#0F172A]">{user?.name}</p>
            <p className="truncate text-xs text-[#64748B]">{user?.email}</p>
            <div className="mt-2 flex items-center gap-1.5">
              <span className="inline-flex items-center gap-1 rounded bg-blue-50 px-2 py-0.5 text-[11px] font-medium text-[#2563EB]">
                <ShieldCheck className="h-3 w-3" />
                Property Owner
              </span>
            </div>
          </div>

          <div className="py-1">
            <button
              type="button"
              role="menuitem"
              onClick={() => go('/owner/properties')}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
            >
              <Building2 className="h-4 w-4 text-[#64748B]" />
              My Properties
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => go('/owner/settings')}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
            >
              <Settings className="h-4 w-4 text-[#64748B]" />
              Account & Profile Settings
            </button>
          </div>

          <div className="border-t border-[#E2E8F0] pt-1">
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                onLogout?.();
              }}
              className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs font-medium text-[#DC2626] hover:bg-red-50"
            >
              <LogOut className="h-4 w-4" />
              Sign Out
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
