import { useMemo, useState } from 'react';
import {
  Building2,
  FileBadge2,
  FileText,
  HardDrive,
  History,
  MessageSquareWarning,
  RotateCcw,
} from 'lucide-react';
import { Link, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { DateRangeFilter } from '../../components/common/DateRangeFilter';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { PropertySelector } from '../../components/common/PropertySelector';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { COMPLAINT_CATEGORIES } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { passportService } from '../../services/passportService';
import { formatCurrency, formatDate } from '../../utils/formatters';

export function PropertyPassportPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedPropertyId = searchParams.get('propertyId') || 'all';

  const [search, setSearch] = useState('');
  const [assetFilter, setAssetFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [typeFilter, setTypeFilter] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');

  const { data, loading, error, refetch } = useAsyncData(
    () => passportService.getPropertyPassport(selectedPropertyId),
    [selectedPropertyId]
  );

  const handlePropertyChange = (propId) => {
    setAssetFilter('all');
    if (propId === 'all') {
      setSearchParams({});
    } else {
      setSearchParams({ propertyId: propId });
    }
  };

  const filteredRecords = useMemo(() => {
    const records = data?.records || [];
    const q = search.trim().toLowerCase();
    return records.filter((rec) => {
      const okSearch =
        !q ||
        rec.title.toLowerCase().includes(q) ||
        rec.assetName.toLowerCase().includes(q) ||
        rec.performedBy.toLowerCase().includes(q) ||
        rec.notes.toLowerCase().includes(q);
      const okAsset = assetFilter === 'all' || rec.assetId === assetFilter;
      const okCategory = categoryFilter === 'all' || rec.complaintCategory === categoryFilter;
      const okType = typeFilter === 'all' || rec.recordType === typeFilter;
      const okFrom = !dateFrom || rec.date >= dateFrom;
      const okTo = !dateTo || rec.date <= dateTo;
      return okSearch && okAsset && okCategory && okType && okFrom && okTo;
    });
  }, [data, search, assetFilter, categoryFilter, typeFilter, dateFrom, dateTo]);

  const resetFilters = () => {
    setSearch('');
    setAssetFilter('all');
    setCategoryFilter('all');
    setTypeFilter('all');
    setDateFrom('');
    setDateTo('');
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader
          title="Property Passport"
          subtitle="Unified digital maintenance memory, asset lifecycle, inspections, and warranties."
        />
        <LoadingSkeleton variant="detail" />
      </div>
    );
  }

  if (error || !data) {
    return (
      <ErrorState
        title="Unable to load Property Passport"
        message={error}
        onRetry={refetch}
      />
    );
  }

  const { properties, selectedProperty, units, assets, complaints, documents } = data;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Digital Property Passport"
        subtitle="Unified building memory: asset inventory, preventive inspections, repair verification, and warranty records."
        badge={
          <span className="inline-flex items-center gap-1 rounded-md border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-xs font-medium text-[#2563EB]">
            <FileBadge2 className="h-3.5 w-3.5" />
            Property Memory Sync
          </span>
        }
        actions={
          <PropertySelector
            properties={properties}
            value={selectedPropertyId}
            onChange={handlePropertyChange}
            label=""
            className="w-full sm:w-72"
          />
        }
      />

      {/* Property & Building Details Card */}
      {selectedProperty ? (
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs">
          <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-semibold text-[#0F172A]">{selectedProperty.name}</h2>
                <StatusBadge status={selectedProperty.status} />
              </div>
              <p className="mt-1 text-xs text-[#64748B]">
                {selectedProperty.address} · Makani {selectedProperty.makaniNumber} · Built {selectedProperty.yearBuilt}
              </p>
            </div>
            <Link
              to={`/owner/properties/${selectedProperty.id}`}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-semibold text-[#2563EB] hover:bg-blue-50"
            >
              <Building2 className="h-3.5 w-3.5" />
              Open Property Profile
            </Link>
          </div>
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-5 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 text-xs">
            <div>
              <span className="text-[#64748B]">Units Tracked</span>
              <p className="mt-0.5 font-semibold text-[#0F172A]">
                {selectedProperty.occupiedUnits}/{selectedProperty.totalUnits} Occupied
              </p>
            </div>
            <div>
              <span className="text-[#64748B]">Registered Assets</span>
              <p className="mt-0.5 font-semibold text-[#0F172A]">{assets.length}</p>
            </div>
            <div>
              <span className="text-[#64748B]">Passport Records</span>
              <p className="mt-0.5 font-semibold text-[#0F172A]">{data.records.length}</p>
            </div>
            <div>
              <span className="text-[#64748B]">Cooling Plant</span>
              <p className="mt-0.5 font-semibold text-[#0F172A] truncate">
                {selectedProperty.chillerProvider}
              </p>
            </div>
            <div>
              <span className="text-[#64748B]">AMC Status</span>
              <p className="mt-0.5 font-semibold text-[#0F172A]">{selectedProperty.amcStatus}</p>
            </div>
          </div>
        </section>
      ) : (
        <section className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs">
            <p className="text-xs text-[#64748B]">Properties Covered</p>
            <p className="mt-1 text-xl font-semibold text-[#0F172A]">{properties.length}</p>
          </div>
          <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs">
            <p className="text-xs text-[#64748B]">Sampled Units Roster</p>
            <p className="mt-1 text-xl font-semibold text-[#0F172A]">{units.length}</p>
          </div>
          <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs">
            <p className="text-xs text-[#64748B]">Tracked MEP Assets</p>
            <p className="mt-1 text-xl font-semibold text-[#0F172A]">{assets.length}</p>
          </div>
          <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs">
            <p className="text-xs text-[#64748B]">Maintenance & Audit Logs</p>
            <p className="mt-1 text-xl font-semibold text-[#0F172A]">{data.records.length}</p>
          </div>
        </section>
      )}

      {/* Asset Inventory & Warranty Status */}
      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <HardDrive className="h-4 w-4 text-[#2563EB]" />
            <h2 className="text-base font-semibold text-[#0F172A]">
              Asset Inventory & Warranties ({assets.length})
            </h2>
          </div>
        </div>
        {assets.length === 0 ? (
          <EmptyState title="No assets recorded for this property" />
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-[#E2E8F0] text-left text-xs">
              <thead className="bg-[#F8FAFC] text-[11px] font-semibold uppercase text-[#64748B]">
                <tr>
                  <th className="px-4 py-3">Asset</th>
                  <th className="px-4 py-3">Model / Location</th>
                  <th className="px-4 py-3">Installed</th>
                  <th className="px-4 py-3">Warranty</th>
                  <th className="px-4 py-3">Condition</th>
                  <th className="px-4 py-3">Last Serviced</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#E2E8F0]">
                {assets.map((asset) => (
                  <tr key={asset.id}>
                    <td className="px-4 py-3 font-semibold text-[#0F172A]">{asset.name}</td>
                    <td className="px-4 py-3 text-[#64748B]">
                      {asset.manufacturerModel} · {asset.location}
                    </td>
                    <td className="px-4 py-3 text-[#64748B] whitespace-nowrap">
                      {formatDate(asset.installationDate)}
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      <StatusBadge status={asset.warrantyStatus} />
                      {asset.warrantyExpiry && (
                        <span className="ml-1.5 text-[11px] text-[#64748B]">
                          ({formatDate(asset.warrantyExpiry)})
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3"><StatusBadge status={asset.condition} /></td>
                    <td className="px-4 py-3 text-[#64748B] whitespace-nowrap">
                      {formatDate(asset.lastServicedAt)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Maintenance, Inspection & Verification History with Filters */}
      <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4">
        <div className="flex items-center gap-2">
          <History className="h-4 w-4 text-[#2563EB]" />
          <h2 className="text-base font-semibold text-[#0F172A]">
            Maintenance, Repair & Inspection History
          </h2>
        </div>

        <div className="grid grid-cols-1 gap-3 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5 sm:grid-cols-2 lg:grid-cols-5">
          <div className="sm:col-span-2 flex flex-col justify-end">
            <SearchInput
              value={search}
              onChange={setSearch}
              placeholder="Search maintenance record, asset, or technician..."
              ariaLabel="Search passport history"
            />
          </div>
          <FilterDropdown
            label="Asset"
            value={assetFilter}
            onChange={setAssetFilter}
            options={assets.map((a) => ({ value: a.id, label: a.name }))}
          />
          <FilterDropdown
            label="Complaint Category"
            value={categoryFilter}
            onChange={setCategoryFilter}
            options={COMPLAINT_CATEGORIES.map((c) => ({ value: c, label: c }))}
          />
          <FilterDropdown
            label="Maintenance Type"
            value={typeFilter}
            onChange={setTypeFilter}
            options={[
              { value: 'Preventive', label: 'Preventive' },
              { value: 'Corrective', label: 'Corrective' },
              { value: 'Inspection', label: 'Inspection' },
              { value: 'Emergency', label: 'Emergency' },
              { value: 'Verification', label: 'Verification' },
            ]}
          />
          <div className="sm:col-span-2 lg:col-span-4">
            <DateRangeFilter
              dateFrom={dateFrom}
              dateTo={dateTo}
              onDateFromChange={setDateFrom}
              onDateToChange={setDateTo}
            />
          </div>
          <div className="flex items-end justify-end">
            <button
              type="button"
              onClick={resetFilters}
              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset
            </button>
          </div>
        </div>

        {filteredRecords.length === 0 ? (
          <EmptyState title="No maintenance records match your filters" />
        ) : (
          <div className="space-y-3">
            {filteredRecords.map((rec) => (
              <div
                key={rec.id}
                className="flex flex-col gap-2 rounded-lg border border-[#E2E8F0] p-4 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-[#0F172A]">
                      {rec.recordType}
                    </span>
                    <span className="rounded bg-blue-50 px-2 py-0.5 text-[11px] font-medium text-[#2563EB]">
                      {rec.complaintCategory}
                    </span>
                    <p className="text-sm font-semibold text-[#0F172A]">{rec.title}</p>
                  </div>
                  <p className="text-xs text-[#64748B]">
                    {rec.propertyName} · {rec.assetName} · {rec.performedBy} · {formatDate(rec.date)}
                  </p>
                  <p className="text-xs text-[#64748B]">{rec.notes}</p>
                </div>

                <div className="flex flex-wrap items-center gap-3 shrink-0">
                  {rec.relatedComplaintId && (
                    <Link
                      to={`/owner/complaints/${rec.relatedComplaintId}`}
                      className="text-xs font-semibold text-[#2563EB] hover:underline"
                    >
                      {rec.relatedComplaintId}
                    </Link>
                  )}
                  <span className="text-xs font-semibold text-[#0F172A]">
                    {formatCurrency(rec.costAed)}
                  </span>
                  <StatusBadge status={rec.verificationStatus} />
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Previous Complaints & Documents Grid */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3 lg:col-span-7">
          <div className="flex items-center gap-2">
            <MessageSquareWarning className="h-4 w-4 text-[#2563EB]" />
            <h2 className="text-base font-semibold text-[#0F172A]">
              Complaint History ({complaints.length})
            </h2>
          </div>
          <div className="divide-y divide-[#E2E8F0]">
            {complaints.slice(0, 6).map((cmp) => (
              <Link
                key={cmp.id}
                to={`/owner/complaints/${cmp.id}`}
                className="flex items-center justify-between gap-3 py-2.5 hover:bg-slate-50 rounded px-1"
              >
                <div className="min-w-0">
                  <p className="truncate text-xs font-semibold text-[#0F172A]">
                    <span className="text-[#2563EB] mr-2">{cmp.id}</span>
                    {cmp.title}
                  </p>
                  <p className="text-[11px] text-[#64748B]">
                    {cmp.propertyName} · Unit {cmp.unitNumber} · {formatDate(cmp.submittedAt)}
                  </p>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <TierBadge tier={cmp.tier} compact />
                  <StatusBadge status={cmp.status} />
                </div>
              </Link>
            ))}
          </div>
        </section>

        <section className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-3 lg:col-span-5">
          <div className="flex items-center gap-2">
            <FileText className="h-4 w-4 text-[#2563EB]" />
            <h2 className="text-base font-semibold text-[#0F172A]">
              Compliance & Warranty Documents ({documents.length})
            </h2>
          </div>
          <div className="divide-y divide-[#E2E8F0]">
            {documents.map((doc) => (
              <div
                key={doc.id}
                className="flex items-center justify-between gap-2 py-2.5 text-xs"
              >
                <div className="min-w-0">
                  <p className="truncate font-medium text-[#0F172A]">{doc.name}</p>
                  <p className="text-[11px] text-[#64748B]">
                    {doc.propertyName} · {doc.type} · {doc.size}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    toast.info(`Document "${doc.name}" download requires connected object storage service.`)
                  }
                  className="shrink-0 rounded-md border border-[#E2E8F0] px-2.5 py-1 text-[11px] font-medium text-[#0F172A] hover:bg-slate-50"
                >
                  View
                </button>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
