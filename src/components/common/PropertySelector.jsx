import { Building2 } from 'lucide-react';
import { cn } from '../../utils/formatters';

export function PropertySelector({
  properties = [],
  value,
  onChange,
  includeAllOption = true,
  allLabel = 'All Assigned Properties',
  label = 'Property Scope',
  className = '',
}) {
  return (
    <div className={cn('flex flex-col gap-1', className)}>
      {label && (
        <label htmlFor="property-selector" className="text-xs font-medium text-[#64748B]">
          {label}
        </label>
      )}
      <div className="relative">
        <Building2
          className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[#64748B]"
          aria-hidden="true"
        />
        <select
          id="property-selector"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="h-9 w-full rounded-lg border border-[#E2E8F0] bg-white pl-9 pr-8 text-sm font-medium text-[#0F172A] focus:border-[#2563EB] focus:outline-none focus:ring-2 focus:ring-[#2563EB]/15"
        >
          {includeAllOption && <option value="all">{allLabel}</option>}
          {properties.map((prop) => (
            <option key={prop.id} value={prop.id}>
              {prop.name} ({prop.district})
            </option>
          ))}
        </select>
      </div>
    </div>
  );
}
