import { cn } from '../../utils/formatters';

export function ChartCard({ title, subtitle, action, children, className = '' }) {
  return (
    <section
      className={cn(
        'rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs',
        className
      )}
    >
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h2 className="text-base font-semibold text-[#0F172A]">{title}</h2>
          {subtitle && <p className="mt-0.5 text-xs text-[#64748B]">{subtitle}</p>}
        </div>
        {action && <div className="shrink-0">{action}</div>}
      </div>
      <div>{children}</div>
    </section>
  );
}
