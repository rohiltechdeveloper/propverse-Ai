import { useMemo, useState } from 'react';
import { zodResolver } from '@hookform/resolvers/zod';
import { LayoutGrid, List, Plus, RotateCcw, X } from 'lucide-react';
import { useForm } from 'react-hook-form';
import { toast } from 'sonner';
import { z } from 'zod';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { PropertyCard } from '../../components/properties/PropertyCard';
import { PROPERTY_TYPES } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { propertyService } from '../../services/propertyService';

const createPropertySchema = z.object({
  name: z.string().trim().min(2, 'Property name is required.'),
  address: z.string().trim().min(4, 'Address is required.'),
  district: z.string().trim().min(2, 'Community / district is required.'),
  propertyType: z.string().min(1),
  ownershipScope: z.enum(['single_unit', 'multi_unit', 'full_building']).default('full_building'),
  totalUnits: z.coerce.number().int().min(1, 'At least 1 unit required.'),
  occupiedUnits: z.coerce.number().int().min(0),
  floors: z.coerce.number().int().min(1).default(1),
  yearBuilt: z.coerce.number().int().min(1980).max(2030).default(2024),
  totalAreaSqFt: z.coerce.number().int().min(1).optional().or(z.literal('')),
  makaniNumber: z.string().trim().max(40).optional(),
  titleDeedNumber: z.string().trim().max(80).optional(),
  masterCommunity: z.string().trim().max(120).optional(),
  chillerProvider: z.string().trim().optional(),
  dewaPremiseNumber: z.string().trim().max(40).optional(),
  amcStatus: z.string().trim().max(120).optional(),
  amcExpiryDate: z.string().trim().optional(),
  securityDeskPhone: z.string().trim().max(40).optional(),
  emergencyAccessNotes: z.string().trim().max(1000).optional(),
  summary: z.string().trim().max(400).optional(),
});

const DUBAI_COOLING_OPTIONS = [
  'Empower District Cooling',
  'Emicool District Cooling',
  'Tabreed District Cooling',
  'Central VRF',
  'Split AC',
];

export function PropertiesPage() {
  const { data: properties, loading, error, refetch } = useAsyncData(
    () => propertyService.getProperties(),
    []
  );

  const [viewMode, setViewMode] = useState('grid');
  const [search, setSearch] = useState('');
  const [propertyType, setPropertyType] = useState('all');
  const [occupancyStatus, setOccupancyStatus] = useState('all');
  const [sortBy, setSortBy] = useState('name_asc');
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [saving, setSaving] = useState(false);

  const form = useForm({
    resolver: zodResolver(createPropertySchema),
    defaultValues: {
      name: '',
      address: '',
      district: 'Dubai Marina',
      propertyType: 'Residential Tower',
      ownershipScope: 'full_building',
      totalUnits: 12,
      occupiedUnits: 10,
      floors: 6,
      yearBuilt: 2024,
      totalAreaSqFt: '',
      makaniNumber: '',
      titleDeedNumber: '',
      masterCommunity: '',
      chillerProvider: 'Empower District Cooling',
      dewaPremiseNumber: '',
      amcStatus: 'Active',
      amcExpiryDate: '',
      securityDeskPhone: '',
      emergencyAccessNotes: '',
      summary: '',
    },
  });

  const handleAddProperty = async (values) => {
    setSaving(true);
    try {
      await propertyService.createProperty(values);
      toast.success(`Added "${values.name}" to your portfolio`);
      form.reset();
      setAddModalOpen(false);
      await refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to add property.');
    } finally {
      setSaving(false);
    }
  };

  const filteredProperties = useMemo(() => {
    if (!properties) return [];
    const q = search.trim().toLowerCase();
    const list = properties.filter((p) => {
      const matchesSearch =
        !q ||
        p.name.toLowerCase().includes(q) ||
        p.address.toLowerCase().includes(q) ||
        p.district.toLowerCase().includes(q);
      const matchesType = propertyType === 'all' || p.propertyType === propertyType;
      const matchesOccupancy =
        occupancyStatus === 'all' || p.occupancyStatus === occupancyStatus;
      return matchesSearch && matchesType && matchesOccupancy;
    });

    return [...list].sort((a, b) => {
      if (sortBy === 'name_desc') return b.name.localeCompare(a.name);
      if (sortBy === 'complaints_desc') return b.openComplaintsCount - a.openComplaintsCount;
      if (sortBy === 'complaints_asc') return a.openComplaintsCount - b.openComplaintsCount;
      return a.name.localeCompare(b.name);
    });
  }, [properties, search, propertyType, occupancyStatus, sortBy]);

  const resetFilters = () => {
    setSearch('');
    setPropertyType('all');
    setOccupancyStatus('all');
    setSortBy('name_asc');
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader
          title="My Properties"
          subtitle="Properties assigned to your owner account."
        />
        <LoadingSkeleton variant="cards" count={6} />
      </div>
    );
  }

  if (error) {
    return (
      <ErrorState
        title="Unable to load assigned properties"
        message={error}
        onRetry={refetch}
      />
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="My Properties"
        subtitle={`Showing ${filteredProperties.length} of ${properties?.length || 0} properties assigned to your owner account.`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setAddModalOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-[#1D4ED8]"
            >
              <Plus className="h-4 w-4" />
              Add Property
            </button>
            <div className="inline-flex rounded-lg border border-[#E2E8F0] bg-white p-1">
              <button
                type="button"
                onClick={() => setViewMode('grid')}
                aria-label="Grid view"
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium ${
                  viewMode === 'grid'
                    ? 'bg-[#2563EB] text-white'
                    : 'text-[#64748B] hover:text-[#0F172A]'
                }`}
              >
                <LayoutGrid className="h-3.5 w-3.5" />
                Grid
              </button>
              <button
                type="button"
                onClick={() => setViewMode('list')}
                aria-label="List view"
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium ${
                  viewMode === 'list'
                    ? 'bg-[#2563EB] text-white'
                    : 'text-[#64748B] hover:text-[#0F172A]'
                }`}
              >
                <List className="h-3.5 w-3.5" />
                List
              </button>
            </div>
          </div>
        }
      />

      {/* Filter Toolbar */}
      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs sm:grid-cols-2 lg:grid-cols-5">
        <div className="sm:col-span-2 lg:col-span-2 flex flex-col justify-end">
          <SearchInput
            value={search}
            onChange={setSearch}
            placeholder="Search by property name, Dubai district, or address..."
            ariaLabel="Search properties"
          />
        </div>
        <FilterDropdown
          label="Property Type"
          value={propertyType}
          onChange={setPropertyType}
          options={PROPERTY_TYPES.map((t) => ({ value: t, label: t }))}
        />
        <FilterDropdown
          label="Occupancy Status"
          value={occupancyStatus}
          onChange={setOccupancyStatus}
          options={[
            { value: 'Full Occupancy', label: 'Full Occupancy' },
            { value: 'High Occupancy', label: 'High Occupancy' },
            { value: 'Partial Vacancy', label: 'Partial Vacancy' },
          ]}
        />
        <div className="flex flex-col gap-1">
          <label htmlFor="property-sort" className="text-xs font-medium text-[#64748B]">
            Sort By
          </label>
          <select
            id="property-sort"
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value)}
            className="h-9 rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm text-[#0F172A] focus:border-[#2563EB] focus:outline-none"
          >
            <option value="name_asc">Name (A–Z)</option>
            <option value="name_desc">Name (Z–A)</option>
            <option value="complaints_desc">Open Complaints (High–Low)</option>
            <option value="complaints_asc">Open Complaints (Low–High)</option>
          </select>
        </div>
      </div>

      {filteredProperties.length === 0 ? (
        <EmptyState
          title="No properties match your filters"
          description="Clear or modify your search query and property filters."
          action={
            <button
              type="button"
              onClick={resetFilters}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset Filters
            </button>
          }
        />
      ) : viewMode === 'grid' ? (
        <div className="grid grid-cols-1 gap-5 md:grid-cols-2 xl:grid-cols-3">
          {filteredProperties.map((prop) => (
            <PropertyCard key={prop.id} property={prop} viewMode="grid" />
          ))}
        </div>
      ) : (
        <div className="space-y-3">
          {filteredProperties.map((prop) => (
            <PropertyCard key={prop.id} property={prop} viewMode="list" />
          ))}
        </div>
      )}

      {addModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-xl border border-[#E2E8F0] bg-white shadow-xl">
            <div className="sticky top-0 flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4">
              <div>
                <h2 className="text-base font-semibold text-[#0F172A]">Register Property (Dubai Operational Profile)</h2>
                <p className="text-xs text-[#64748B]">Maintenance, compliance & emergency details only — no rental or bank data required.</p>
              </div>
              <button
                type="button"
                onClick={() => setAddModalOpen(false)}
                className="rounded-md p-1 text-[#64748B] hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={form.handleSubmit(handleAddProperty)} className="p-5 space-y-5">
              {/* Section 1: Required Basics */}
              <div className="space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-[#2563EB]">1. Required Basics</h3>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="sm:col-span-2">
                    <label className="block text-xs font-medium text-[#0F172A]">Property Name / Building Title *</label>
                    <input type="text" placeholder="e.g., Marina Gate Tower II" {...form.register('name')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                    {form.formState.errors.name && <p className="mt-1 text-xs text-[#DC2626]">{form.formState.errors.name.message}</p>}
                  </div>
                  <div className="sm:col-span-2">
                    <label className="block text-xs font-medium text-[#0F172A]">Street Address *</label>
                    <input type="text" placeholder="e.g., King Salman Bin Abdulaziz Al Saud St" {...form.register('address')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                    {form.formState.errors.address && <p className="mt-1 text-xs text-[#DC2626]">{form.formState.errors.address.message}</p>}
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">Community / District *</label>
                    <input type="text" placeholder="Dubai Marina, JVC, Business Bay..." {...form.register('district')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">Property Type</label>
                    <select {...form.register('propertyType')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm">
                      {PROPERTY_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">Ownership Scope</label>
                    <select {...form.register('ownershipScope')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm">
                      <option value="full_building">Full Building / Portfolio</option>
                      <option value="multi_unit">Multiple Units</option>
                      <option value="single_unit">Single Unit</option>
                    </select>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label className="block text-xs font-medium text-[#0F172A]">Total Units *</label>
                      <input type="number" {...form.register('totalUnits')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-[#0F172A]">Occupied</label>
                      <input type="number" {...form.register('occupiedUnits')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                    </div>
                  </div>
                </div>
              </div>

              {/* Section 2: Dubai Identifiers */}
              <div className="space-y-3 border-t border-[#E2E8F0] pt-4">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-[#2563EB]">2. Dubai Identifiers (Optional)</h3>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">Makani Number (10 digits)</label>
                    <input type="text" placeholder="e.g., 19304 66219" {...form.register('makaniNumber')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">DLD / Title Deed Number</label>
                    <input type="text" placeholder="Owner/Manager confidential" {...form.register('titleDeedNumber')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">Master Community / Developer</label>
                    <input type="text" placeholder="e.g., Emaar, Nakheel, Damac" {...form.register('masterCommunity')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <div>
                      <label className="block text-xs font-medium text-[#0F172A]">Floors</label>
                      <input type="number" {...form.register('floors')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2 text-sm" />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-[#0F172A]">Year</label>
                      <input type="number" {...form.register('yearBuilt')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2 text-sm" />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-[#0F172A]">Sq. Ft.</label>
                      <input type="number" {...form.register('totalAreaSqFt')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2 text-sm" />
                    </div>
                  </div>
                </div>
              </div>

              {/* Section 3: Maintenance, Utilities & Emergency Readiness */}
              <div className="space-y-3 border-t border-[#E2E8F0] pt-4">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-[#2563EB]">3. Maintenance & Emergency Readiness</h3>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">Cooling System / Provider</label>
                    <select {...form.register('chillerProvider')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm">
                      {DUBAI_COOLING_OPTIONS.map((c) => <option key={c} value={c}>{c}</option>)}
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">DEWA Premise Number (9 digits)</label>
                    <input type="text" placeholder="Owner/Manager confidential" {...form.register('dewaPremiseNumber')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">AMC Status</label>
                    <input type="text" placeholder="e.g., Active (HVAC & Elevator)" {...form.register('amcStatus')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-[#0F172A]">AMC Expiry Date</label>
                    <input type="date" {...form.register('amcExpiryDate')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="block text-xs font-medium text-[#0F172A]">24/7 Security Desk / Concierge Phone</label>
                    <input type="text" placeholder="e.g., +971 4 550 0000" {...form.register('securityDeskPhone')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="block text-xs font-medium text-[#0F172A]">Emergency Access Instructions (Tier 1 Dispatch)</label>
                    <textarea rows={2} placeholder="Gate code, riser room location, or main breaker access notes (hidden from tenants)" {...form.register('emergencyAccessNotes')} className="mt-1 w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="block text-xs font-medium text-[#0F172A]">Property Overview Notes</label>
                    <textarea rows={2} {...form.register('summary')} className="mt-1 w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
                  </div>
                </div>
              </div>

              <div className="flex justify-end gap-2 border-t border-[#E2E8F0] pt-4">
                <button type="button" onClick={() => setAddModalOpen(false)} className="rounded-lg border border-[#E2E8F0] px-4 py-2 text-xs font-medium text-[#0F172A]">Cancel</button>
                <button type="submit" disabled={saving} className="rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60">Register Property</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
