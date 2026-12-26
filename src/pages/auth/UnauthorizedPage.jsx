import { ShieldAlert } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { ALL_SYSTEM_ROLES } from '../../constants/domain';
import { useAuth } from '../../context/useAuth';

export function UnauthorizedPage() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  const roleMeta = user?.role ? ALL_SYSTEM_ROLES[user.role] : null;

  const handleReturnToLogin = async () => {
    await logout();
    navigate('/login', { replace: true });
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#F8FAFC] px-4">
      <div className="w-full max-w-md rounded-xl border border-[#E2E8F0] bg-white p-7 text-center shadow-sm">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-red-50 text-[#DC2626]">
          <ShieldAlert className="h-6 w-6" />
        </div>
        <h1 className="mt-4 text-lg font-semibold text-[#0F172A]">
          Access Restricted to Property Owners
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-[#64748B]">
          This web application is restricted strictly to <strong>Property Owner / Property Manager</strong> accounts.
          {roleMeta && !roleMeta.allowed && (
            <>
              {' '}
              Your current role (<strong>{roleMeta.label}</strong>) is served via the{' '}
              <strong>{roleMeta.portal}</strong>.
            </>
          )}
        </p>
        <div className="mt-6 flex flex-col gap-2">
          <button
            type="button"
            onClick={handleReturnToLogin}
            className="w-full rounded-lg bg-[#2563EB] px-4 py-2.5 text-sm font-medium text-white hover:bg-[#1D4ED8]"
          >
            Switch Account / Return to Login
          </button>
        </div>
      </div>
    </div>
  );
}
