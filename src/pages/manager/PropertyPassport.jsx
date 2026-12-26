import { useState } from 'react';
import { FileBadge2, HardDrive, History } from 'lucide-react';
import { Link } from 'react-router-dom';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { PropertySelector } from '../../components/common/PropertySelector';
import { StatusBadge } from '../../components/common/StatusBadge';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerService } from '../../services/managerService';
import { formatDate } from '../../utils/formatters';

export function PropertyPassport() {
  const [propertyId, setPropertyId] = useState('all');
  const { data, loading, error, refetch } = useAsyncData(
    () => managerService.getPropertyPassport(propertyId),
    [propertyId]
  );

  if (loading) return <LoadingSkeleton variant="detail" />;
  if (error || !data) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Property Passport"
        subtitle="Shared digital Property Memory — asset inventory, serial numbers, warranties, inspections, and verified maintenance history."
        badge={<span className="inline-flex items-center gap-1 rounded-md border border-blue-200 bg-blue-50 px-2 py-0.5 text-xs font-medium text-[#2563EB]"><FileBadge2 className="h-3.5 w-3.5" /> Unified Model</span>}
        actions={<PropertySelector properties={data.properties} value={propertyId} onChange={setPropertyId} label="" className="w-full sm:w-72" />}
      />

      {data.selectedProperty && (
        <div className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs text-xs grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div><p className="text-[#64748B]">Property</p><p className="font-semibold text-[#0F172A]">{data.selectedProperty.name}</p></div>
          <div><p className="text-[#64748B]">Owner</p><p className="font-semibold text-[#0F172A]">{data.selectedProperty.ownerName}</p></div>
          <div><p className="text-[#64748B]">Cooling Plant</p><p className="font-semibold text-[#0F172A]">{data.selectedProperty.coolingSystem}</p></div>
          <div><p className="text-[#64748B]">Makani</p><p className="font-semibold text-[#0F172A]">{data.selectedProperty.makaniNumber}</p></div>
        </div>
      )}

      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
        <h2 className="flex items-center gap-2 text-base font-semibold text-[#0F172A]"><HardDrive className="h-4 w-4 text-[#2563EB]" /> Asset Inventory ({data.assets.length})</h2>
        {data.assets.length === 0 ? <EmptyState title="No registered assets" /> : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-[#E2E8F0] text-left text-xs">
              <thead className="bg-[#F8FAFC] text-[11px] font-semibold uppercase text-[#64748B]">
                <tr><th className="px-4 py-3">Asset</th><th className="px-4 py-3">Category</th><th className="px-4 py-3">Model / Serial</th><th className="px-4 py-3">Installed</th><th className="px-4 py-3">Warranty</th><th className="px-4 py-3">Last Maintenance</th><th className="px-4 py-3">Condition</th></tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {data.assets.map((a) => (
                  <tr key={a.id}>
                    <td className="px-4 py-3 font-semibold text-[#0F172A]">{a.name}</td>
                    <td className="px-4 py-3 text-[#64748B]">{a.category}</td>
                    <td className="px-4 py-3 text-[#64748B]">{a.model} · {a.serialNumber}</td>
                    <td className="px-4 py-3 whitespace-nowrap text-[#64748B]">{formatDate(a.installationDate)}</td>
                    <td className="px-4 py-3 whitespace-nowrap"><StatusBadge status={a.warrantyStatus} /></td>
                    <td className="px-4 py-3 whitespace-nowrap text-[#64748B]">{formatDate(a.lastMaintenance)}</td>
                    <td className="px-4 py-3"><StatusBadge status={a.condition} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3">
        <h2 className="flex items-center gap-2 text-base font-semibold text-[#0F172A]"><History className="h-4 w-4 text-[#2563EB]" /> Maintenance & Verification Records ({data.records.length})</h2>
        {data.records.map((r) => (
          <div key={r.id} className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 rounded-lg border border-[#E2E8F0] p-3.5 text-xs">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded bg-slate-100 px-2 py-0.5 font-semibold">{r.recordType}</span>
                <span className="font-semibold text-[#0F172A]">{r.title}</span>
              </div>
              <p className="mt-1 text-[#64748B]">{r.performedBy} · {formatDate(r.date)} · {r.notes}</p>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {r.complaintId && <Link to={`/manager/complaints/${r.complaintId}`} className="font-semibold text-[#2563EB] hover:underline">{r.complaintId}</Link>}
              <StatusBadge status={r.verificationStatus} />
            </div>
          </div>
        ))}
      </section>
    </div>
  );
}
