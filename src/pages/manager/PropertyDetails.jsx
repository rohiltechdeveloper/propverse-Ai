import { useState } from 'react';
import {
  ArrowLeft,
  Building2,
  DoorOpen,
  FileText,
  HardDrive,
  History,
  Lock,
  MapPin,
  MessageSquareWarning,
  Pencil,
  UserCheck,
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
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerPropertyService } from '../../services/managerPropertyService';
import { formatDate } from '../../utils/formatters';

const TABS = [
  { key: 'overview', label: 'Overview', icon: Building2 },
  { key: 'units', label: 'Units', icon: DoorOpen },
  { key: 'tenants', label: 'Tenants', icon: Users },
  { key: 'complaints', label: 'Complaints', icon: MessageSquareWarning },
  { key: 'assets', label: 'Assets', icon: HardDrive },
  { key: 'history', label: 'Maintenance History', icon: History },
  { key: 'documents', label: 'Documents', icon: FileText },
  { key: 'owner', label: 'Property Owner', icon: UserCheck },
];

export function PropertyDetails() {
  const { propertyId } = useParams();
  const navigate = useNavigate();
  const [activeTab, setActiveTab] = useState('overview');
  const [editOpen, setEditOpen] = useState(false);
  const [editForm, setEditForm] = useState(null);

  const { data: property, loading, error, refetch } = useAsyncData(
    () => managerPropertyService.getPropertyById(propertyId),
    [propertyId]
  );

  if (loading) return <LoadingSkeleton variant="detail" />;
  if (error || !property) return <ErrorState title="Property unavailable" message={error} onRetry={refetch} />;

  const handleSaveOps = async (e) => {
    e.preventDefault();
    try {
      await managerPropertyService.updateOperationalDetails(property.id, editForm);
      toast.success('Operational details updated');
      setEditOpen(false);
      await refetch();
    } catch (err) {
      toast.error(err?.message || 'Unable to update operational details.');
    }
  };

  return (
    <div className="space-y-6">
      <Link to="/manager/properties" className="inline-flex items-center gap-1.5 text-xs font-medium text-[#64748B] hover:text-[#2563EB]">
        <ArrowLeft className="h-3.5 w-3.5" /> Back to Assigned Properties
      </Link>

      <section className="overflow-hidden rounded-xl border border-[#E2E8F0] bg-white shadow-xs">
        <div className="grid grid-cols-1 lg:grid-cols-12">
          <img src={property.imageUrl} alt={property.name} className="h-44 w-full object-cover lg:h-full lg:col-span-4 border-b lg:border-b-0 lg:border-r border-[#E2E8F0]" />
          <div className="p-6 lg:col-span-8 space-y-4">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div>
                <div className="flex flex-wrap gap-2">
                  <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-[#64748B]">Property ID #{property.id}</span>
                  <span className="rounded bg-blue-50 px-2 py-0.5 text-[11px] font-semibold text-[#2563EB]">{property.propertyType}</span>
                  <StatusBadge status={property.maintenanceStatus === 'Healthy' ? 'Good' : property.maintenanceStatus === 'Watchlist' ? 'Fair' : 'Attention Required'} labelOverride={property.maintenanceStatus} />
                </div>
                <h1 className="mt-2 text-2xl font-semibold text-[#0F172A]">{property.name}</h1>
                <p className="mt-1 flex items-center gap-1 text-sm text-[#64748B]"><MapPin className="h-4 w-4" />{property.address}</p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setEditForm({ maintenanceStatus: property.maintenanceStatus, summary: property.summary, amcStatus: property.amcStatus });
                  setEditOpen(true);
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3 py-2 text-xs font-semibold text-[#0F172A] hover:bg-slate-50"
              >
                <Pencil className="h-3.5 w-3.5" /> Update Operational Info
              </button>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 text-xs">
              <div><p className="text-[#64748B]">Owner</p><p className="font-semibold text-[#0F172A]">{property.ownerName}</p></div>
              <div><p className="text-[#64748B]">Assigned Since</p><p className="font-semibold text-[#0F172A]">{formatDate(property.assignmentDate)}</p></div>
              <div><p className="text-[#64748B]">Occupancy</p><p className="font-semibold text-[#0F172A]">{property.occupiedUnits}/{property.totalUnits} ({property.vacantUnits} vacant)</p></div>
              <div><p className="text-[#64748B]">Health Score</p><p className="font-semibold text-[#0F172A]">{property.healthScore}%</p></div>
            </div>
          </div>
        </div>
      </section>

      <div className="rounded-t-xl border-b border-[#E2E8F0] bg-white px-4 pt-2">
        <div className="flex gap-1 overflow-x-auto" role="tablist">
          {TABS.map((t) => {
            const Icon = t.icon;
            return (
              <button
                key={t.key}
                type="button"
                role="tab"
                aria-selected={activeTab === t.key}
                onClick={() => setActiveTab(t.key)}
                className={`inline-flex shrink-0 items-center gap-1.5 border-b-2 px-3 py-3 text-xs font-semibold ${activeTab === t.key ? 'border-[#2563EB] text-[#2563EB]' : 'border-transparent text-[#64748B] hover:text-[#0F172A]'}`}
              >
                <Icon className="h-3.5 w-3.5" /> {t.label}
              </button>
            );
          })}
        </div>
      </div>

      <div className="rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs">
        {activeTab === 'overview' && (
          <div className="space-y-4">
            <p className="text-sm leading-relaxed text-[#64748B]">{property.summary}</p>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
              <div className="rounded-lg border border-[#E2E8F0] p-3"><p className="text-[#64748B]">Floors</p><p className="mt-0.5 font-semibold">{property.floors}</p></div>
              <div className="rounded-lg border border-[#E2E8F0] p-3"><p className="text-[#64748B]">Year Built</p><p className="mt-0.5 font-semibold">{property.yearBuilt}</p></div>
              <div className="rounded-lg border border-[#E2E8F0] p-3"><p className="text-[#64748B]">Cooling</p><p className="mt-0.5 font-semibold">{property.coolingSystem}</p></div>
              <div className="rounded-lg border border-[#E2E8F0] p-3"><p className="text-[#64748B]">AMC Status</p><p className="mt-0.5 font-semibold">{property.amcStatus}</p></div>
            </div>
            <div className="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-[#64748B]">
              <Lock className="h-3.5 w-3.5" /> Property ownership transfer and owner-only settings are restricted to the Property Owner portal.
            </div>
          </div>
        )}

        {activeTab === 'units' && (
          property.units?.length ? (
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-[#E2E8F0] text-left text-xs">
                <thead className="bg-[#F8FAFC] text-[11px] font-semibold uppercase text-[#64748B]">
                  <tr><th className="px-4 py-3">Unit</th><th className="px-4 py-3">Floor</th><th className="px-4 py-3">Type</th><th className="px-4 py-3">Occupancy</th><th className="px-4 py-3">Condition</th></tr>
                </thead>
                <tbody className="divide-y divide-[#E2E8F0]">
                  {property.units.map((u) => (
                    <tr key={u.id}><td className="px-4 py-3 font-semibold">{u.unitNumber}</td><td className="px-4 py-3">{u.floor}</td><td className="px-4 py-3">{u.unitType}</td><td className="px-4 py-3"><StatusBadge status={u.occupied ? 'Active' : 'submitted'} labelOverride={u.occupied ? 'Occupied' : 'Vacant'} /></td><td className="px-4 py-3">{u.maintenanceStatus}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <EmptyState title="No units listed" />
        )}

        {activeTab === 'tenants' && (
          property.tenants?.length ? (
            <div className="divide-y divide-[#E2E8F0]">
              {property.tenants.map((t) => (
                <div key={t.id} className="flex items-center justify-between py-3 text-xs">
                  <div><p className="font-semibold text-[#0F172A]">{t.name}</p><p className="text-[#64748B]">Unit {t.unitNumber} · {t.contactDisplay}</p></div>
                  <StatusBadge status="Active" labelOverride={t.occupancyStatus} />
                </div>
              ))}
            </div>
          ) : <EmptyState title="No tenants registered" />
        )}

        {activeTab === 'complaints' && (
          property.complaints?.length ? (
            <div className="divide-y divide-[#E2E8F0]">
              {property.complaints.map((c) => (
                <div key={c.id} onClick={() => navigate(`/manager/complaints/${c.id}`)} className="flex cursor-pointer flex-col sm:flex-row sm:items-center sm:justify-between gap-2 py-3 hover:bg-slate-50 px-2 rounded">
                  <div><p className="text-xs font-semibold text-[#0F172A]"><span className="text-[#2563EB] mr-2">{c.id}</span>{c.title}</p><p className="text-[11px] text-[#64748B]">Unit {c.unitNumber} · {formatDate(c.submittedAt)}</p></div>
                  <div className="flex items-center gap-2"><TierBadge tier={c.tier} compact /><StatusBadge status={c.status} /></div>
                </div>
              ))}
            </div>
          ) : <EmptyState title="No complaints for this property" />
        )}

        {activeTab === 'assets' && (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {(property.assets || []).map((a) => (
              <div key={a.id} className="rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-4 text-xs space-y-1">
                <div className="flex justify-between"><span className="font-semibold text-[#0F172A]">{a.name}</span><StatusBadge status={a.condition} /></div>
                <p className="text-[#64748B]">{a.model} · S/N: {a.serialNumber}</p>
                <p className="text-[#64748B]">Installed {formatDate(a.installationDate)} · Warranty: {a.warrantyStatus}</p>
              </div>
            ))}
          </div>
        )}

        {activeTab === 'history' && (
          <div className="space-y-2.5">
            {(property.maintenanceHistory || []).map((rec) => (
              <div key={rec.id} className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 rounded-lg border border-[#E2E8F0] p-3.5 text-xs">
                <div><p className="font-semibold text-[#0F172A]">{rec.title}</p><p className="text-[#64748B]">{rec.recordType} · {rec.performedBy} · {formatDate(rec.date)}</p></div>
                <StatusBadge status={rec.verificationStatus} />
              </div>
            ))}
          </div>
        )}

        {activeTab === 'documents' && (
          <div className="divide-y divide-[#E2E8F0]">
            {(property.documents || []).map((d) => (
              <div key={d.id} className="flex items-center justify-between py-3 text-xs">
                <div><p className="font-medium text-[#0F172A]">{d.name}</p><p className="text-[#64748B]">{d.type} · Updated {formatDate(d.updatedAt)} · {d.size}</p></div>
                <button type="button" onClick={() => toast.info(`Document download for "${d.name}" requires connected file storage.`)} className="rounded border border-[#E2E8F0] px-2.5 py-1 text-xs">Download</button>
              </div>
            ))}
          </div>
        )}

        {activeTab === 'owner' && property.owner && (
          <div className="rounded-xl border border-[#E2E8F0] bg-[#F8FAFC] p-5 text-xs space-y-2 max-w-lg">
            <p className="text-base font-semibold text-[#0F172A]">{property.owner.name}</p>
            <p className="text-[#64748B]">{property.owner.entity} · {property.owner.location}</p>
            <p><strong className="text-[#0F172A]">Office Contact:</strong> {property.owner.email}</p>
            <p><strong className="text-[#0F172A]">Approval Threshold:</strong> AED {property.owner.approvalThresholdAed.toLocaleString()}</p>
            <p><strong className="text-[#0F172A]">Preferred Updates:</strong> {property.owner.preferredChannel}</p>
          </div>
        )}
      </div>

      {editOpen && editForm && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-md rounded-xl border border-[#E2E8F0] bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] px-5 py-4">
              <h2 className="text-base font-semibold text-[#0F172A]">Update Operational Info</h2>
              <button type="button" onClick={() => setEditOpen(false)}><X className="h-4 w-4 text-[#64748B]" /></button>
            </div>
            <form onSubmit={handleSaveOps} className="p-5 space-y-3 text-xs">
              <div>
                <label className="block font-medium text-[#0F172A]">Maintenance Status</label>
                <select value={editForm.maintenanceStatus} onChange={(e) => setEditForm((f) => ({ ...f, maintenanceStatus: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm">
                  <option value="Healthy">Healthy</option>
                  <option value="Watchlist">Watchlist</option>
                  <option value="Attention Required">Attention Required</option>
                </select>
              </div>
              <div>
                <label className="block font-medium text-[#0F172A]">AMC Status Note</label>
                <input type="text" value={editForm.amcStatus} onChange={(e) => setEditForm((f) => ({ ...f, amcStatus: e.target.value }))} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm" />
              </div>
              <div>
                <label className="block font-medium text-[#0F172A]">Operational Summary</label>
                <textarea rows={3} value={editForm.summary} onChange={(e) => setEditForm((f) => ({ ...f, summary: e.target.value }))} className="mt-1 w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setEditOpen(false)} className="rounded-lg border border-[#E2E8F0] px-3 py-1.5 font-medium">Cancel</button>
                <button type="submit" className="rounded-lg bg-[#2563EB] px-3.5 py-1.5 font-semibold text-white">Save Changes</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
