import { cn } from '../../utils/formatters';

const ACCENT_MAP = {
  blue: 'bg-blue-50 text-[#2563EB] border-blue-100',
  red: 'bg-red-50 text-[#DC2626] border-red-100',
  amber: 'bg-amber-50 text-[#D97706] border-amber-100',
  green: 'bg-emerald-50 text-[#16A34A] border-emerald-100',
  slate: 'bg-slate-100 text-slate-700 border-slate-200',
};

export function StatCard({
  title,
  value,
  subtitle,
  icon: Icon,
  accent = 'blue',
  onClick,
  alertHighlight = false,
}) {
  const Wrapper = onClick ? 'button' : 'div';
  return (
    <Wrapper
      type={onClick ? 'button' : undefined}
      onClick={onClick}
      className={cn(
        'w-full text-left rounded-xl border bg-white p-5 shadow-xs transition-all',
        alertHighlight ? 'border-red-200 bg-red-50/20' : 'border-[#E2E8F0]',
        onClick && 'hover:border-[#2563EB]/40 hover:shadow-sm cursor-pointer'
      )}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-xs font-medium uppercase tracking-wide text-[#64748B] truncate">
            {title}
          </p>
          <p className="mt-2 text-2xl font-semibold tracking-tight text-[#0F172A] tabular-nums">
            {value}
          </p>
        </div>
        {Icon && (
          <div
            className={cn(
              'flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border',
              ACCENT_MAP[accent] || ACCENT_MAP.blue
            )}
          >
            <Icon className="h-5 w-5" aria-hidden="true" />
          </div>
        )}
      </div>
      {subtitle && (
        <p className="mt-2.5 text-xs text-[#64748B] line-clamp-1">{subtitle}</p>
      )}
    </Wrapper>
  );
}
