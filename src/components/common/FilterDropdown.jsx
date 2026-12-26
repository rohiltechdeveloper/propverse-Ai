import { cn } from '../../utils/formatters';

export function FilterDropdown({
  label,
  value,
  onChange,
  options = [],
  allLabel = 'All',
  id,
  className = '',
}) {
  const selectId = id || `filter-${label?.toLowerCase().replace(/\s+/g, '-')}`;
  return (
    <div className={cn('flex flex-col gap-1', className)}>
      {label && (
        <label htmlFor={selectId} className="text-xs font-medium text-[#64748B]">
          {label}
        </label>
      )}
      <select
        id={selectId}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-9 rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm text-[#0F172A] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
      >
        <option value="all">{allLabel}</option>
        {options.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
    </div>
  );
}
