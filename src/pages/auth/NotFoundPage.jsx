import { Compass } from 'lucide-react';
import { Link } from 'react-router-dom';

export function NotFoundPage() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-[#F8FAFC] px-4">
      <div className="w-full max-w-md rounded-xl border border-[#E2E8F0] bg-white p-7 text-center shadow-sm">
        <Compass className="mx-auto h-10 w-10 text-[#64748B]" />
        <h1 className="mt-4 text-lg font-semibold text-[#0F172A]">Page not found</h1>
        <p className="mt-1 text-sm text-[#64748B]">The requested Property Manager route does not exist.</p>
        <Link to="/manager/dashboard" className="mt-5 inline-flex rounded-lg bg-[#2563EB] px-4 py-2 text-sm font-medium text-white hover:bg-[#1D4ED8]">
          Back to Manager Dashboard
        </Link>
      </div>
    </div>
  );
}
