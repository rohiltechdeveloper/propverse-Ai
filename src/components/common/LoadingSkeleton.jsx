export function LoadingSkeleton({ variant = 'cards', count = 6 }) {
  if (variant === 'table') {
    return (
      <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-3 animate-pulse">
        <div className="h-8 w-1/3 rounded bg-slate-200" />
        <div className="space-y-2.5 pt-2">
          {Array.from({ length: count }).map((_, idx) => (
            <div key={idx} className="h-11 rounded-lg bg-slate-100" />
          ))}
        </div>
      </div>
    );
  }

  if (variant === 'detail') {
    return (
      <div className="space-y-4 animate-pulse">
        <div className="h-24 rounded-xl border border-[#E2E8F0] bg-white p-5" />
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div className="h-64 rounded-xl border border-[#E2E8F0] bg-white lg:col-span-2" />
          <div className="h-64 rounded-xl border border-[#E2E8F0] bg-white" />
        </div>
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 animate-pulse">
      {Array.from({ length: count }).map((_, idx) => (
        <div key={idx} className="h-28 rounded-xl border border-[#E2E8F0] bg-white p-5">
          <div className="h-3.5 w-24 rounded bg-slate-200" />
          <div className="mt-4 h-7 w-16 rounded bg-slate-200" />
          <div className="mt-3 h-3 w-36 rounded bg-slate-100" />
        </div>
      ))}
    </div>
  );
}
