import { ShieldCheck } from 'lucide-react';
import { Link } from 'react-router-dom';

export function RolePlaceholderPage({ roleLabel, description }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-[#FBF9FC] px-4 py-12 text-center">
      <div className="w-full max-w-md rounded-2xl border border-[#E5E7EB] bg-white p-8 shadow-sm space-y-4">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[#0F2442] text-[#34D399]">
          <ShieldCheck className="h-6 w-6" />
        </div>
        <h1 className="text-xl font-bold text-[#0F172A]">{roleLabel} Workspace</h1>
        <p className="text-sm text-[#64748B]">{description}</p>
        <div className="flex flex-col gap-2 pt-2 sm:flex-row sm:justify-center">
          <Link
            to="/owner/dashboard"
            className="rounded-xl bg-[#0F2442] px-4 py-2.5 text-xs font-semibold text-white hover:bg-[#000E26]"
          >
            Go to Owner Dashboard
          </Link>
          <Link
            to="/login"
            className="rounded-xl border border-[#E5E7EB] bg-white px-4 py-2.5 text-xs font-semibold text-[#0F172A] hover:bg-slate-50"
          >
            Sign In
          </Link>
        </div>
      </div>
    </div>
  );
}
