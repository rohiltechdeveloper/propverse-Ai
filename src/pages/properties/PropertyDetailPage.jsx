import { useState } from 'react';
import {
  ArrowLeft,
  Building2,
  FileBadge2,
  FileCheck2,
  FileText,
  HardDrive,
  History,
  Lock,
  MapPin,
  MessageSquareWarning,
  Pencil,
  UserPlus,
  Users,
  X,
} from 'lucide-react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import { CreateTenantModal } from '../../components/properties/CreateTenantModal';
import { LegalVerificationPanel } from '../../components/properties/LegalVerificationPanel';
import { useAsyncData } from '../../hooks/useAsyncData';
import { propertyService } from '../../services/propertyService';
import { formatCurrency, formatDate } from '../../utils/formatters';

const TABS = [
  { key: 'overview', label: 'Overview', icon: Building2 },
  { key: 'units', label: 'Units & Tenants', icon: Users },
  { key: 'complaints', label: 'Complaints', icon: MessageSquareWarning },
  { key: 'assets', label: 'Assets', icon: HardDrive },
  { key: 'history', label: 'Maintenance History', icon: History },
  { key: 'documents', label: 'Documents', icon: FileText },
  { key: 'legal', label: 'Legal Verification', icon: FileCheck2 },
];

export function PropertyDetailPage() {
  const { propertyId } = useParams();
  const navigate = useNavigate();
  const [activeTab, setActiveTab] = useState('overview');
  const [editOpen, setEditOpen] = useState(false);
  const [createTenantOpen, setCreateTenantOpen] = useState(false);
  const [editValues, setEditValues] = useState(null);
  const [savingEdit, setSavingEdit] = useState(false);

  const { data: property, loading, error, refetch } = useAsyncData(
    () => propertyService.getPropertyById(propertyId),
    [propertyId]
  );

  const openEditModal = () => {
    if (!property) return;
    setEditValues({
      name: property.name,
      address: property.address,
      district: property.district,
      totalUnits: property.totalUnits,
      occupiedUnits: property.occupiedUnits,
      makaniNumber: property.makaniNumber === 'Pending' ? '' : (property.makaniNumber || ''),
      titleDeedNumber: property.titleDeedNumber || '',
      masterCommunity: property.masterCommunity || '',
      dewaPremiseNumber: property.dewaPremiseNumber || '',
      amcStatus: property.amcStatus === 'Not Specified' ? '' : (property.amcStatus || ''),
      amcExpiryDate: property.amcExpiryDate || '',
      securityDeskPhone: property.securityDeskPhone || '',
      emergencyAccessNotes: property.emergencyAccessNotes || '',
      summary: property.summary || '',
    });
    setEditOpen(true);
  };

  const handleSaveEdit = async (e) => {
    e.preventDefault();
    if (!editValues?.name?.trim()) return;
    setSavingEdit(true);
    try {
      await propertyService.updateProperty(property.id, editValues);
      toast.success('Property details updated');
      setEditOpen(false);
      await refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to update property details.');
    } finally {
      setSavingEdit(false);
    }
  };

  if (loading) {
    return <LoadingSkeleton variant="detail" />;
  }

  if (error || !property) {
    return (
      <ErrorState
        title="Property details unavailable"
        message={error}
        onRetry={refetch}
      />
    );
  }

  const occupancyPct = property.totalUnits
    ? Math.round((property.occupiedUnits / property.totalUnits) * 100)
    : 0;

  return (
    <div className="space-y-6">
      <div>
        <Link
          to="/owner/properties"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#64748B] hover:text-[#2563EB]"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to My Properties
        </Link>
      </div>

      {/* Property Banner Header */}
      <section className="overflow-hidden rounded-xl border border-[#E2E8F0] bg-white shadow-xs">
        <div className="grid grid-cols-1 lg:grid-cols-12">
          <div className="h-48 lg:h-auto lg:col-span-4 border-b lg:border-b-0 lg:border-r border-[#E2E8F0] bg-slate-100">
            <img
              src={property.imageUrl}
              alt={property.name}
              className="h-full w-full object-cover"
            />
          </div>
          <div className="p-6 lg:col-span-8 flex flex-col justify-between gap-4">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-[#475569] tabular-nums">
                    Property ID: #{property.id}
                  </span>
                  <span className="rounded bg-blue-50 px-2 py-0.5 text-[11px] font-semibold text-[#2563EB]">
                    {property.propertyType}
                  </span>
                  <StatusBadge status={property.status} />
                  <StatusBadge status={property.riskLevel} />
                </div>
                <h1 className="mt-2 text-xl font-semibold text-[#0F172A] sm:text-2xl">
                  {property.name}
                </h1>
                <p className="mt-1 flex items-center gap-1.5 text-sm text-[#64748B]">
                  <MapPin className="h-4 w-4 shrink-0" />
                  {property.address}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2 shrink-0">
                <button
                  type="button"
                  onClick={openEditModal}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3 py-2 text-xs font-semibold text-[#0F172A] hover:bg-slate-50"
                >
                  <Pencil className="h-3.5 w-3.5 text-[#64748B]" />
                  Edit Property
                </button>
                <Link
                  to={`/owner/property-passport?propertyId=${property.id}`}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-semibold text-[#0F172A] hover:bg-slate-50"
                >
                  <FileBadge2 className="h-4 w-4 text-[#2563EB]" />
                  Open Property Passport
                </Link>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-5 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3.5">
              <div>
                <p className="text-[11px] text-[#64748B]">Property ID</p>
                <p className="mt-0.5 text-sm font-semibold text-[#0F172A] tabular-nums">
                  #{property.id}
                </p>
              </div>
              <div>
                <p className="text-[11px] text-[#64748B]">Occupancy</p>
                <p className="mt-0.5 text-sm font-semibold text-[#0F172A]">
                  {property.occupiedUnits}/{property.totalUnits} ({occupancyPct}%)
                </p>
              </div>
              <div>
                <p className="text-[11px] text-[#64748B]">Open Complaints</p>
                <p className="mt-0.5 text-sm font-semibold text-[#0F172A]">
                  {property.openComplaintsCount}
                </p>
              </div>
              <div>
                <p className="text-[11px] text-[#64748B]">Makani Reference</p>
                <p className="mt-0.5 text-sm font-semibold text-[#0F172A]">
                  {property.makaniNumber}
                </p>
              </div>
              <div>
                <p className="text-[11px] text-[#64748B]">AMC Status</p>
                <p className="mt-0.5 text-xs font-semibold text-[#0F172A]">
                  {property.amcStatus}
                </p>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Tabs Navigation */}
      <div className="border-b border-[#E2E8F0] bg-white rounded-t-xl px-4 pt-2">
        <div className="flex gap-1 overflow-x-auto" role="tablist" aria-label="Property sections">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.key;
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveTab(tab.key)}
                className={`inline-flex shrink-0 items-center gap-2 border-b-2 px-3.5 py-3 text-xs font-semibold transition-colors ${
                  active
                    ? 'border-[#2563EB] text-[#2563EB]'
                    : 'border-transparent text-[#64748B] hover:text-[#0F172A]'
                }`}
              >
                <Icon className="h-4 w-4" />
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Tab Content */}
      <div className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs">
        {activeTab === 'overview' && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
            <div className="lg:col-span-2 space-y-4">
              <h2 className="text-base font-semibold text-[#0F172A]">Property Summary</h2>
              <p className="text-sm leading-relaxed text-[#64748B]">{property.summary}</p>
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 pt-2">
                <div className="rounded-lg border border-[#E2E8F0] p-3.5">
                  <p className="text-xs text-[#64748B]">District</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">{property.district}</p>
                </div>
                <div className="rounded-lg border border-[#E2E8F0] p-3.5">
                  <p className="text-xs text-[#64748B]">Year Built</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">{property.yearBuilt}</p>
                </div>
                <div className="rounded-lg border border-[#E2E8F0] p-3.5">
                  <p className="text-xs text-[#64748B]">Floors</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">{property.floors}</p>
                </div>
                <div className="rounded-lg border border-[#E2E8F0] p-3.5">
                  <p className="text-xs text-[#64748B]">Gross Area</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">
                    {property.totalAreaSqFt?.toLocaleString()} sq.ft
                  </p>
                </div>
                <div className="rounded-lg border border-[#E2E8F0] p-3.5 sm:col-span-2">
                  <p className="text-xs text-[#64748B]">Cooling Infrastructure</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">
                    {property.chillerProvider}
                  </p>
                </div>
                <div className="rounded-lg border border-[#E2E8F0] p-3.5">
                  <p className="text-xs text-[#64748B]">Master Community</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">
                    {property.masterCommunity || 'Not Specified'}
                  </p>
                </div>
                <div className="rounded-lg border border-[#E2E8F0] p-3.5">
                  <p className="text-xs text-[#64748B]">DLD / Title Deed #</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">
                    {property.titleDeedNumber || 'Not Added'}
                  </p>
                </div>
                <div className="rounded-lg border border-[#E2E8F0] p-3.5">
                  <p className="text-xs text-[#64748B]">DEWA Premise #</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">
                    {property.dewaPremiseNumber || 'Not Added'}
                  </p>
                </div>
                <div className="rounded-lg border border-[#E2E8F0] p-3.5">
                  <p className="text-xs text-[#64748B]">AMC Expiry</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">
                    {property.amcExpiryDate ? formatDate(property.amcExpiryDate) : 'Not Set'}
                  </p>
                </div>
                <div className="rounded-lg border border-[#E2E8F0] p-3.5 sm:col-span-2">
                  <p className="text-xs text-[#64748B]">24/7 Security Desk</p>
                  <p className="mt-1 text-sm font-semibold text-[#0F172A]">
                    {property.securityDeskPhone || 'Not Provided'}
                  </p>
                </div>
                {property.emergencyAccessNotes && (
                  <div className="rounded-lg border border-amber-200 bg-amber-50/60 p-3.5 sm:col-span-3">
                    <p className="text-xs font-semibold text-amber-900">Emergency Access Instructions (Confidential)</p>
                    <p className="mt-1 text-xs text-amber-900/90">{property.emergencyAccessNotes}</p>
                  </div>
                )}
              </div>
            </div>

              <div className="rounded-xl border border-[#E2E8F0] bg-[#F8FAFC] p-4 space-y-3">
              <h3 className="text-sm font-semibold text-[#0F172A]">Maintenance & Manager Snapshot</h3>
              <div className="flex justify-between text-xs">
                <span className="text-[#64748B]">Assigned Property Manager</span>
                <Link to="/owner/managers" className="font-semibold text-[#2563EB] hover:underline">
                  {property.assignedManager?.name || 'Unassigned'}
                </Link>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-[#64748B]">Maintenance Health Score</span>
                <span className="font-semibold text-[#0F172A]">{property.healthScore ?? 85}% ({property.healthStatus})</span>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-[#64748B]">Total Logged Complaints</span>
                <span className="font-semibold text-[#0F172A]">{property.totalComplaintsCount}</span>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-[#64748B]">Critical Complaints Open</span>
                <span className="font-semibold text-[#DC2626]">{property.criticalComplaintsCount}</span>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-[#64748B]">Tracked MEP Assets</span>
                <span className="font-semibold text-[#0F172A]">{property.assets?.length || 0}</span>
              </div>
              <div className="flex justify-between text-xs">
                <span className="text-[#64748B]">Maintenance Log Entries</span>
                <span className="font-semibold text-[#0F172A]">
                  {property.maintenanceHistory?.length || 0}
                </span>
              </div>
            </div>
          </div>
        )}

        {activeTab === 'units' && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-blue-200 bg-blue-50/70 px-4 py-2.5 text-xs text-blue-900">
              <span className="inline-flex items-center gap-1.5">
                <Lock className="h-3.5 w-3.5 text-[#2563EB]" />
                Privacy Guard: Sensitive tenant KYC data (Emirates ID, passport, and private personal contact details) are masked for owner dashboard safety.
              </span>
              <button
                type="button"
                onClick={() => setCreateTenantOpen(true)}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-[#2563EB] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#1D4ED8]"
              >
                <UserPlus className="h-3.5 w-3.5" />
                Create Tenant Login
              </button>
            </div>

            {property.units?.length === 0 ? (
              <EmptyState title="No unit records listed" />
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-[#E2E8F0] text-left text-xs">
                  <thead className="bg-[#F8FAFC] text-[11px] font-semibold uppercase text-[#64748B]">
                    <tr>
                      <th className="px-4 py-3">Unit</th>
                      <th className="px-4 py-3">Floor</th>
                      <th className="px-4 py-3">Type</th>
                      <th className="px-4 py-3">Area</th>
                      <th className="px-4 py-3">Occupancy</th>
                      <th className="px-4 py-3">Tenant Reference</th>
                      <th className="px-4 py-3">Condition</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E2E8F0]">
                    {property.units.map((u) => (
                      <tr key={u.id}>
                        <td className="px-4 py-3 font-semibold text-[#0F172A]">{u.unitNumber}</td>
                        <td className="px-4 py-3 text-[#64748B]">{u.floor}</td>
                        <td className="px-4 py-3 text-[#0F172A]">{u.type}</td>
                        <td className="px-4 py-3 text-[#64748B]">{u.areaSqFt} sq.ft</td>
                        <td className="px-4 py-3">
                          <StatusBadge status={u.occupied ? 'Active' : 'Partial Vacancy'} labelOverride={u.occupied ? 'Occupied' : 'Vacant'} />
                        </td>
                        <td className="px-4 py-3 text-[#0F172A]">{u.tenantName || '—'}</td>
                        <td className="px-4 py-3"><StatusBadge status={u.condition || 'Good'} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {activeTab === 'complaints' && (
          <div>
            {property.complaints?.length === 0 ? (
              <EmptyState title="No complaints logged for this property" />
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-[#E2E8F0] text-left text-xs">
                  <thead className="bg-[#F8FAFC] text-[11px] font-semibold uppercase text-[#64748B]">
                    <tr>
                      <th className="px-4 py-3">ID</th>
                      <th className="px-4 py-3">Title</th>
                      <th className="px-4 py-3">Unit</th>
                      <th className="px-4 py-3">Category</th>
                      <th className="px-4 py-3">Tier</th>
                      <th className="px-4 py-3">Status</th>
                      <th className="px-4 py-3">Submitted</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#E2E8F0]">
                    {property.complaints.map((c) => (
                      <tr
                        key={c.id}
                        onClick={() => navigate(`/owner/complaints/${c.id}`)}
                        className="cursor-pointer hover:bg-slate-50"
                      >
                        <td className="px-4 py-3 font-semibold text-[#2563EB]">{c.id}</td>
                        <td className="px-4 py-3 font-medium text-[#0F172A]">{c.title}</td>
                        <td className="px-4 py-3 text-[#64748B]">{c.unitNumber}</td>
                        <td className="px-4 py-3 text-[#64748B]">{c.category}</td>
                        <td className="px-4 py-3"><TierBadge tier={c.tier} compact /></td>
                        <td className="px-4 py-3"><StatusBadge status={c.status} /></td>
                        <td className="px-4 py-3 text-[#64748B]">{formatDate(c.submittedAt)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        {activeTab === 'assets' && (
          <div>
            {property.assets?.length === 0 ? (
              <EmptyState title="No registered assets for this property" />
            ) : (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {property.assets.map((asset) => (
                  <div
                    key={asset.id}
                    className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-4 space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <p className="text-sm font-semibold text-[#0F172A]">{asset.name}</p>
                        <p className="text-xs text-[#64748B]">
                          {asset.manufacturerModel} · {asset.location}
                        </p>
                      </div>
                      <StatusBadge status={asset.condition} />
                    </div>
                    <div className="grid grid-cols-2 gap-2 pt-2 text-xs">
                      <div>
                        <span className="text-[#64748B]">Installed:</span>{' '}
                        <span className="font-medium text-[#0F172A]">{formatDate(asset.installationDate)}</span>
                      </div>
                      <div>
                        <span className="text-[#64748B]">Warranty:</span>{' '}
                        <StatusBadge status={asset.warrantyStatus} />
                      </div>
                      <div>
                        <span className="text-[#64748B]">Last Service:</span>{' '}
                        <span className="font-medium text-[#0F172A]">{formatDate(asset.lastServicedAt)}</span>
                      </div>
                      <div>
                        <span className="text-[#64748B]">Next Due:</span>{' '}
                        <span className="font-medium text-[#0F172A]">{formatDate(asset.nextServiceDue)}</span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {activeTab === 'history' && (
          <div>
            {property.maintenanceHistory?.length === 0 ? (
              <EmptyState title="No maintenance records logged yet" />
            ) : (
              <div className="space-y-3">
                {property.maintenanceHistory.map((rec) => (
                  <div
                    key={rec.id}
                    className="flex flex-col gap-2 rounded-lg border border-[#E2E8F0] p-4 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-[#0F172A]">
                          {rec.recordType}
                        </span>
                        <span className="text-sm font-semibold text-[#0F172A]">{rec.title}</span>
                      </div>
                      <p className="mt-1 text-xs text-[#64748B]">
                        {rec.assetName} · By {rec.performedBy} · {formatDate(rec.date)}
                      </p>
                      <p className="mt-1 text-xs text-[#64748B]">{rec.notes}</p>
                    </div>
                    <div className="flex items-center gap-3 shrink-0">
                      <span className="text-xs font-semibold text-[#0F172A]">
                        {formatCurrency(rec.costAed)}
                      </span>
                      <StatusBadge status={rec.verificationStatus} />
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {activeTab === 'documents' && (
          <div>
            {property.documents?.length === 0 ? (
              <EmptyState title="No compliance or contract documents attached" />
            ) : (
              <div className="divide-y divide-[#E2E8F0]">
                {property.documents.map((doc) => (
                  <div
                    key={doc.id}
                    className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="flex items-center gap-3">
                      <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-50 text-[#2563EB]">
                        <FileText className="h-4 w-4" />
                      </div>
                      <div>
                        <p className="text-sm font-medium text-[#0F172A]">{doc.name}</p>
                        <p className="text-xs text-[#64748B]">
                          {doc.type} · Updated {formatDate(doc.updatedAt)} · {doc.size}
                        </p>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const blob = await propertyService.downloadPropertyDocument(property.id, doc.id);
                          const url = URL.createObjectURL(blob);
                          const a = document.createElement('a');
                          a.href = url;
                          a.download = doc.filename || `${doc.name}.pdf`;
                          document.body.appendChild(a);
                          a.click();
                          a.remove();
                          URL.revokeObjectURL(url);
                        } catch (err) {
                          toast.error(err?.message || `Unable to download "${doc.name}".`);
                        }
                      }}
                      className="rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
                    >
                      Download
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        {activeTab === 'legal' && <LegalVerificationPanel property={property} />}
      </div>

      {editOpen && editValues && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-xl border border-[#E2E8F0] bg-white shadow-xl">
            <div className="sticky top-0 flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4">
              <h2 className="text-base font-semibold text-[#0F172A]">Edit Property Details</h2>
              <button type="button" onClick={() => setEditOpen(false)} className="rounded-md p-1 text-[#64748B] hover:bg-slate-100">
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleSaveEdit} className="p-5 space-y-3.5">
              <div>
                <label className="block text-xs font-medium text-[#0F172A]">Property Name</label>
                <input type="text" required value={editValues.name} onChange={(e) => setEditValues((v) => ({ ...v, name: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
              </div>
              <div>
                <label className="block text-xs font-medium text-[#0F172A]">Address</label>
                <input type="text" required value={editValues.address} onChange={(e) => setEditValues((v) => ({ ...v, address: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">Total Units</label>
                  <input type="number" min={1} value={editValues.totalUnits} onChange={(e) => setEditValues((v) => ({ ...v, totalUnits: Number(e.target.value) }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">Occupied Units</label>
                  <input type="number" min={0} value={editValues.occupiedUnits} onChange={(e) => setEditValues((v) => ({ ...v, occupiedUnits: Number(e.target.value) }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">Makani Number</label>
                  <input type="text" value={editValues.makaniNumber} onChange={(e) => setEditValues((v) => ({ ...v, makaniNumber: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">DLD / Title Deed #</label>
                  <input type="text" value={editValues.titleDeedNumber} onChange={(e) => setEditValues((v) => ({ ...v, titleDeedNumber: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">Master Community</label>
                  <input type="text" value={editValues.masterCommunity} onChange={(e) => setEditValues((v) => ({ ...v, masterCommunity: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">DEWA Premise #</label>
                  <input type="text" value={editValues.dewaPremiseNumber} onChange={(e) => setEditValues((v) => ({ ...v, dewaPremiseNumber: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">AMC Status</label>
                  <input type="text" value={editValues.amcStatus} onChange={(e) => setEditValues((v) => ({ ...v, amcStatus: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">AMC Expiry Date</label>
                  <input type="date" value={editValues.amcExpiryDate} onChange={(e) => setEditValues((v) => ({ ...v, amcExpiryDate: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                </div>
                <div className="col-span-2">
                  <label className="block text-xs font-medium text-[#0F172A]">24/7 Security Desk Phone</label>
                  <input type="text" value={editValues.securityDeskPhone} onChange={(e) => setEditValues((v) => ({ ...v, securityDeskPhone: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
                </div>
              </div>
              <div>
                <label className="block text-xs font-medium text-[#0F172A]">Emergency Access Notes</label>
                <textarea rows={2} value={editValues.emergencyAccessNotes} onChange={(e) => setEditValues((v) => ({ ...v, emergencyAccessNotes: e.target.value }))} className="mt-1 w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
              </div>
              <div>
                <label className="block text-xs font-medium text-[#0F172A]">Summary Notes</label>
                <textarea rows={2} value={editValues.summary} onChange={(e) => setEditValues((v) => ({ ...v, summary: e.target.value }))} className="mt-1 w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setEditOpen(false)} className="rounded-lg border border-[#E2E8F0] px-4 py-2 text-xs font-medium text-[#0F172A]">Cancel</button>
                <button type="submit" disabled={savingEdit} className="rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60">Save Changes</button>
              </div>
            </form>
          </div>
        </div>
      )}
      <CreateTenantModal
        open={createTenantOpen}
        onClose={() => setCreateTenantOpen(false)}
        property={property}
        onCreate={(payload) => propertyService.createTenant(payload)}
        onCreated={refetch}
      />
    </div>
  );
}
