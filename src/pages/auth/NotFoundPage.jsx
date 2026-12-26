import { Compass } from 'lucide-react';
import { Link } from 'react-router-dom';

export function NotFoundPage() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-[#F8FAFC] px-4">
      <div className="w-full max-w-md rounded-xl border border-[#E2E8F0] bg-white p-7 text-center shadow-sm">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-slate-100 text-[#64748B]">
          <Compass className="h-6 w-6" />
        </div>
        <h1 className="mt-4 text-lg font-semibold text-[#0F172A]">Page not found</h1>
        <p className="mt-1.5 text-sm text-[#64748B]">
          The requested owner portal route does not exist or may have moved.
        </p>
        <Link
          to="/owner/dashboard"
          className="mt-5 inline-flex items-center justify-center rounded-lg bg-[#2563EB] px-4 py-2 text-sm font-medium text-white hover:bg-[#1D4ED8]"
        >
          Back to Owner Overview
        </Link>
      </div>
    </div>
  );
}
