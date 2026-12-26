import { ArrowRight, Building2, MapPin, MessageSquareWarning } from 'lucide-react';
import { Link } from 'react-router-dom';
import { StatusBadge } from '../common/StatusBadge';

export function PropertyCard({ property, viewMode = 'grid' }) {
  const occupancyPct = property.totalUnits
    ? Math.round((property.occupiedUnits / property.totalUnits) * 100)
    : 0;

  if (viewMode === 'list') {
    return (
      <div className="flex flex-col gap-4 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-4 min-w-0">
          <img
            src={property.imageUrl}
            alt={property.name}
            className="h-20 w-28 shrink-0 rounded-lg border border-[#E2E8F0] object-cover"
          />
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-[#64748B] tabular-nums">
                ID #{property.id}
              </span>
              <h3 className="truncate text-base font-semibold text-[#0F172A]">
                {property.name}
              </h3>
              <StatusBadge status={property.status} />
            </div>
            <p className="flex items-center gap-1 text-xs text-[#64748B] truncate">
              <MapPin className="h-3.5 w-3.5 shrink-0" />
              {property.address}
            </p>
            <div className="flex flex-wrap items-center gap-3 text-xs text-[#64748B]">
              <span className="inline-flex items-center gap-1">
                <Building2 className="h-3.5 w-3.5" />
                {property.propertyType}
              </span>
              <span>
                Units: <strong className="text-[#0F172A]">{property.occupiedUnits}/{property.totalUnits}</strong> ({occupancyPct}%)
              </span>
              <span>
                Manager: <strong className="text-[#0F172A]">{property.assignedManager?.name || 'Unassigned'}</strong>
              </span>
              <span className="inline-flex items-center gap-1">
                <MessageSquareWarning className="h-3.5 w-3.5 text-amber-600" />
                Open Complaints: <strong className="text-[#0F172A]">{property.openComplaintsCount}</strong>
              </span>
            </div>
          </div>
        </div>

        <Link
          to={`/owner/properties/${property.id}`}
          className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8]"
        >
          View Details
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>
    );
  }

  return (
    <article className="flex flex-col overflow-hidden rounded-xl border border-[#E2E8F0] bg-white shadow-xs transition-shadow hover:shadow-sm">
      <div className="relative h-40 overflow-hidden border-b border-[#E2E8F0] bg-slate-100">
        <img
          src={property.imageUrl}
          alt={property.name}
          className="h-full w-full object-cover"
        />
        <div className="absolute left-3 top-3 flex items-center gap-1.5">
          <StatusBadge status={property.status} />
        </div>
        {property.criticalComplaintsCount > 0 && (
          <div className="absolute right-3 top-3 rounded-md border border-red-200 bg-[#FEF2F2] px-2 py-0.5 text-[11px] font-semibold text-[#DC2626]">
            {property.criticalComplaintsCount} Critical
          </div>
        )}
      </div>

      <div className="flex flex-1 flex-col p-5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-[#2563EB]">
                {property.propertyType}
              </p>
              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-[#64748B] tabular-nums">
                ID #{property.id}
              </span>
            </div>
            <h3 className="mt-0.5 truncate text-base font-semibold text-[#0F172A]">
              {property.name}
            </h3>
          </div>
        </div>

        <p className="mt-1 flex items-center gap-1 text-xs text-[#64748B] truncate">
          <MapPin className="h-3.5 w-3.5 shrink-0" />
          {property.address}
        </p>

        <div className="mt-4 grid grid-cols-3 gap-2 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 text-center">
          <div>
            <p className="text-[11px] text-[#64748B]">Total Units</p>
            <p className="mt-0.5 text-sm font-semibold text-[#0F172A] tabular-nums">
              {property.totalUnits}
            </p>
          </div>
          <div>
            <p className="text-[11px] text-[#64748B]">Occupied</p>
            <p className="mt-0.5 text-sm font-semibold text-[#0F172A] tabular-nums">
              {property.occupiedUnits} ({occupancyPct}%)
            </p>
          </div>
          <div>
            <p className="text-[11px] text-[#64748B]">Complaints</p>
            <p className="mt-0.5 text-sm font-semibold text-[#0F172A] tabular-nums">
              {property.openComplaintsCount}
            </p>
          </div>
        </div>

        <div className="mt-3 flex items-center justify-between text-xs text-[#64748B]">
          <span className="truncate">
            Manager:{' '}
            <strong className="text-[#0F172A]">
              {property.assignedManager?.name || 'Unassigned'}
            </strong>
          </span>
          <span className="shrink-0 font-semibold text-[#0F172A]">
            Health {property.healthScore ?? 85}%
          </span>
        </div>

        <div className="mt-3 flex items-center justify-between pt-1">
          <StatusBadge status={property.occupancyStatus} />
          <Link
            to={`/owner/properties/${property.id}`}
            className="inline-flex items-center gap-1 text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8]"
          >
            View Details
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </div>
    </article>
  );
}
