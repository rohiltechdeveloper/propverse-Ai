import { useMemo, useState } from 'react';
import { zodResolver } from '@hookform/resolvers/zod';
import {
  ArrowLeftRight,
  Building2,
  CheckCircle2,
  Clock,
  History,
  Mail,
  Phone,
  Plus,
  Trash2,
  UserCog,
  UserPlus,
  Users,
  X,
} from 'lucide-react';
import { useForm } from 'react-hook-form';
import { Link, useOutletContext } from 'react-router-dom';
import { toast } from 'sonner';
import { z } from 'zod';
import { ConfirmationDialog } from '../../components/common/ConfirmationDialog';
import { DataTable } from '../../components/common/DataTable';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { StatCard } from '../../components/common/StatCard';
import { StatusBadge } from '../../components/common/StatusBadge';
import { MANAGER_ASSIGNMENT_STATUSES } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerService } from '../../services/managerService';
import { propertyService } from '../../services/propertyService';
import { formatDate, formatDateTime } from '../../utils/formatters';

const inviteSchema = z.object({
  name: z.string().trim().min(2, 'Manager full name is required.'),
  email: z.string().trim().email('Enter a valid email address.'),
  phone: z.string().trim().min(7, 'Enter a valid phone number.'),
  company: z.string().trim().min(2, 'Company or agency name is required.'),
  specialization: z.string().trim().min(2, 'Specialization is required.'),
  notes: z.string().trim().max(300).optional(),
});

export function ManagersPage() {
  const outletCtx = useOutletContext();
  const { data, loading, error, refetch } = useAsyncData(async () => {
    const [managers, assignments, properties] = await Promise.all([
      managerService.getManagers(),
      managerService.getAssignments(),
      propertyService.getProperties(),
    ]);
    return { managers, assignments, properties };
  }, []);

  const [activeTab, setActiveTab] = useState('managers');
  const [selectedManager, setSelectedManager] = useState(null);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [invitePropertyIds, setInvitePropertyIds] = useState([]);
  const [assignModal, setAssignModal] = useState(null); // { propertyId, managerId, isReassign }
  const [assignReason, setAssignReason] = useState('');
  const [assignNotes, setAssignNotes] = useState('');
  const [removeTarget, setRemoveTarget] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  const inviteForm = useForm({
    resolver: zodResolver(inviteSchema),
    defaultValues: {
      name: '',
      email: '',
      phone: '+971 4 ',
      company: '',
      specialization: 'Residential & MEP Operations',
      notes: '',
    },
  });

  const managers = useMemo(() => data?.managers || [], [data]);
  const assignments = useMemo(() => data?.assignments || [], [data]);
  const properties = useMemo(() => data?.properties || [], [data]);

  const activeAssignments = useMemo(
    () => assignments.filter((a) => a.status === 'active'),
    [assignments]
  );
  const invitedCount = useMemo(
    () => assignments.filter((a) => a.status === 'invited').length,
    [assignments]
  );
  const historicalCount = useMemo(
    () => assignments.filter((a) => ['ended', 'removed'].includes(a.status)).length,
    [assignments]
  );
  const activeManagersCount = useMemo(
    () => new Set(activeAssignments.map((a) => a.managerId)).size,
    [activeAssignments]
  );

  const handleInviteSubmit = async (values) => {
    setSubmitting(true);
    try {
      await managerService.inviteManager({
        ...values,
        propertyIds: invitePropertyIds,
      });
      toast.success(`Invitation sent to ${values.name}`);
      inviteForm.reset();
      setInvitePropertyIds([]);
      setInviteOpen(false);
      await refetch();
      outletCtx?.refreshShellMetadata?.();
    } catch (err) {
      toast.error(err?.message || 'Unable to invite manager.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleAssignSubmit = async (e) => {
    e.preventDefault();
    if (!assignModal?.propertyId || !assignModal?.managerId) {
      toast.error('Select both a property and a manager.');
      return;
    }
    setSubmitting(true);
    try {
      await managerService.assignOrReassignProperty({
        propertyId: assignModal.propertyId,
        managerId: assignModal.managerId,
        reason: assignReason,
        notes: assignNotes,
      });
      toast.success(
        assignModal.isReassign
          ? 'Property reassigned. Previous assignment preserved in history.'
          : 'Manager assigned to property.'
      );
      setAssignModal(null);
      setAssignReason('');
      setAssignNotes('');
      await refetch();
      outletCtx?.refreshShellMetadata?.();
    } catch (err) {
      toast.error(err?.message || 'Unable to update manager assignment.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirmRemove = async (reason) => {
    if (!removeTarget) return;
    setSubmitting(true);
    try {
      await managerService.removeAssignment(removeTarget.id, reason);
      toast.success('Assignment removed and archived in history.');
      setRemoveTarget(null);
      await refetch();
      outletCtx?.refreshShellMetadata?.();
    } catch (err) {
      toast.error(err?.message || 'Unable to remove assignment.');
    } finally {
      setSubmitting(false);
    }
  };

  const propertyAssignmentRows = useMemo(() => {
    return properties.map((prop) => {
      const current = activeAssignments.find((a) => a.propertyId === prop.id) || null;
      return {
        id: prop.id,
        propertyId: prop.id,
        propertyName: prop.name,
        district: prop.district,
        assignment: current,
        managerName: current?.managerName || 'Unassigned',
        status: current?.status || 'unassigned',
        assignedAt: current?.assignedAt || null,
      };
    });
  }, [properties, activeAssignments]);

  const assignmentColumns = [
    {
      key: 'propertyName',
      label: 'Property',
      render: (row) => (
        <div>
          <Link
            to={`/owner/properties/${row.propertyId}`}
            className="font-semibold text-[#2563EB] hover:underline"
          >
            {row.propertyName}
          </Link>
          <p className="text-xs text-[#64748B]">
            ID #{row.propertyId} · {row.district}
          </p>
        </div>
      ),
    },
    {
      key: 'managerName',
      label: 'Assigned Manager',
      render: (row) => (
        <span className={row.assignment ? 'font-medium text-[#0F172A]' : 'text-[#94A3B8]'}>
          {row.managerName}
        </span>
      ),
    },
    {
      key: 'status',
      label: 'Status',
      render: (row) =>
        row.assignment ? (
          <StatusBadge
            status={row.assignment.status === 'active' ? 'Active' : row.assignment.status}
            labelOverride={MANAGER_ASSIGNMENT_STATUSES[row.assignment.status]?.label}
          />
        ) : (
          <StatusBadge status="Partial Vacancy" labelOverride="Unassigned" />
        ),
    },
    {
      key: 'assignedAt',
      label: 'Assigned Since',
      render: (row) => (
        <span className="text-xs text-[#64748B]">
          {row.assignedAt ? formatDate(row.assignedAt) : '—'}
        </span>
      ),
    },
    {
      key: 'actions',
      label: 'Actions',
      render: (row) => (
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => {
              setAssignReason('');
              setAssignNotes('');
              setAssignModal({
                propertyId: row.propertyId,
                managerId: row.assignment?.managerId || managers[0]?.id || '',
                isReassign: Boolean(row.assignment),
              });
            }}
            className="inline-flex items-center gap-1 rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
          >
            <ArrowLeftRight className="h-3.5 w-3.5 text-[#2563EB]" />
            {row.assignment ? 'Reassign' : 'Assign'}
          </button>
          {row.assignment && (
            <button
              type="button"
              onClick={() => setRemoveTarget(row.assignment)}
              className="inline-flex items-center gap-1 rounded-md border border-red-200 bg-white px-2.5 py-1 text-xs font-medium text-[#DC2626] hover:bg-red-50"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Remove
            </button>
          )}
        </div>
      ),
    },
  ];

  const historyColumns = [
    {
      key: 'propertyName',
      label: 'Property',
      render: (row) => (
        <div>
          <span className="font-semibold text-[#0F172A]">{row.propertyName}</span>
          <p className="text-[10px] font-medium text-[#64748B] tabular-nums">
            Property ID #{row.propertyId}
          </p>
        </div>
      ),
    },
    { key: 'managerName', label: 'Property Manager' },
    {
      key: 'status',
      label: 'Assignment Status',
      render: (row) => {
        const meta = MANAGER_ASSIGNMENT_STATUSES[row.status];
        return (
          <StatusBadge
            status={row.status === 'active' ? 'Active' : row.status === 'invited' ? 'pending' : row.status === 'removed' ? 'rejected' : 'submitted'}
            labelOverride={meta?.label || row.status}
          />
        );
      },
    },
    {
      key: 'assignedAt',
      label: 'Assigned Date',
      render: (row) => <span className="text-xs text-[#64748B] whitespace-nowrap">{formatDateTime(row.assignedAt)}</span>,
    },
    {
      key: 'endedAt',
      label: 'Ended / Removed',
      render: (row) => (
        <span className="text-xs text-[#64748B] whitespace-nowrap">
          {row.endedAt ? formatDateTime(row.endedAt) : 'Current'}
        </span>
      ),
    },
    {
      key: 'notes',
      label: 'Audit Notes / Reason',
      render: (row) => (
        <p className="max-w-sm text-xs text-[#64748B]">
          {row.endReason || row.notes || '—'}
        </p>
      ),
    },
  ];

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader
          title="Property Manager Management"
          subtitle="Appoint managers, assign owned properties, and preserve historical assignment records."
        />
        <LoadingSkeleton variant="cards" count={4} />
        <LoadingSkeleton variant="table" count={5} />
      </div>
    );
  }

  if (error) {
    return (
      <ErrorState
        title="Unable to load Property Managers"
        message={error}
        onRetry={refetch}
      />
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Property Manager Management"
        subtitle="Appoint property managers for your owned portfolio. One manager may serve multiple owners; assignment history is never overwritten."
        actions={
          <>
            <button
              type="button"
              onClick={() => {
                setAssignReason('');
                setAssignNotes('');
                setAssignModal({
                  propertyId: properties[0]?.id || '',
                  managerId: managers[0]?.id || '',
                  isReassign: false,
                });
              }}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-semibold text-[#0F172A] shadow-xs hover:bg-slate-50"
            >
              <Plus className="h-4 w-4 text-[#2563EB]" />
              Assign Property
            </button>
            <button
              type="button"
              onClick={() => setInviteOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white shadow-xs hover:bg-[#1D4ED8]"
            >
              <UserPlus className="h-4 w-4" />
              Invite / Request Manager
            </button>
          </>
        }
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          title="Active Managers"
          value={activeManagersCount}
          subtitle="Managing your owned properties"
          icon={UserCog}
          accent="blue"
        />
        <StatCard
          title="Active Assignments"
          value={activeAssignments.length}
          subtitle={`Out of ${properties.length} owned properties`}
          icon={CheckCircle2}
          accent="green"
        />
        <StatCard
          title="Pending Invitations"
          value={invitedCount}
          subtitle="Awaiting manager acceptance"
          icon={Clock}
          accent="amber"
        />
        <StatCard
          title="Historical Records"
          value={historicalCount}
          subtitle="Ended / reassigned audit logs"
          icon={History}
          accent="slate"
        />
      </div>

      {/* Section Tabs */}
      <div className="flex flex-wrap gap-2">
        {[
          { key: 'managers', label: `Managers (${managers.length})` },
          { key: 'assignments', label: `Property Assignments (${properties.length})` },
          { key: 'history', label: `Assignment History (${assignments.length})` },
        ].map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setActiveTab(tab.key)}
            className={`rounded-lg border px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              activeTab === tab.key
                ? 'border-[#2563EB] bg-[#2563EB] text-white'
                : 'border-[#E2E8F0] bg-white text-[#64748B] hover:text-[#0F172A]'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === 'managers' && (
        managers.length === 0 ? (
          <EmptyState
            icon={Users}
            title="No property managers appointed yet"
            description="Invite a property manager to coordinate daily operations, tenant complaints, and technician dispatch."
          />
        ) : (
          <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
            {managers.map((mgr) => (
              <article
                key={mgr.id}
                className="flex flex-col justify-between rounded-xl border border-[#E2E8F0] bg-white p-5 shadow-xs space-y-4"
              >
                <div className="space-y-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-sm font-bold text-[#2563EB]">
                        {mgr.name
                          .split(' ')
                          .map((p) => p[0])
                          .join('')
                          .slice(0, 2)}
                      </div>
                      <div>
                        <h3 className="text-base font-semibold text-[#0F172A]">{mgr.name}</h3>
                        <p className="text-xs text-[#64748B]">{mgr.company}</p>
                      </div>
                    </div>
                    <StatusBadge
                      status={mgr.status === 'active' ? 'Active' : 'pending'}
                      labelOverride={mgr.status === 'active' ? 'Active' : 'Invited'}
                    />
                  </div>

                  <p className="text-xs leading-relaxed text-[#64748B]">{mgr.specialization}</p>

                  {mgr.otherOwnersCount > 0 && (
                    <div className="inline-flex items-center gap-1.5 rounded-md border border-blue-100 bg-blue-50/70 px-2.5 py-1 text-[11px] font-medium text-[#1D4ED8]">
                      <Building2 className="h-3 w-3" />
                      Multi-owner manager: also serves {mgr.otherOwnersCount} other owner(s)
                    </div>
                  )}

                  <div className="grid grid-cols-2 gap-3 rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] p-3 text-xs">
                    <div>
                      <span className="text-[#64748B]">Your Assigned Properties</span>
                      <p className="mt-0.5 text-sm font-semibold text-[#0F172A]">
                        {mgr.activePropertyNames?.length || 0} active
                      </p>
                    </div>
                    <div>
                      <span className="text-[#64748B]">Avg Response (30d)</span>
                      <p className="mt-0.5 text-sm font-semibold text-[#0F172A]">
                        {mgr.activityMetrics?.avgResponseHours
                          ? `${mgr.activityMetrics.avgResponseHours} hrs`
                          : '—'}
                      </p>
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#E2E8F0] pt-3">
                  <button
                    type="button"
                    onClick={() => setSelectedManager(mgr)}
                    className="rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
                  >
                    View Profile
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setAssignReason('');
                      setAssignNotes('');
                      setAssignModal({
                        propertyId: properties[0]?.id || '',
                        managerId: mgr.id,
                        isReassign: false,
                      });
                    }}
                    className="rounded-lg bg-[#2563EB] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#1D4ED8]"
                  >
                    Assign Property
                  </button>
                </div>
              </article>
            ))}
          </div>
        )
      )}

      {activeTab === 'assignments' && (
        <DataTable columns={assignmentColumns} rows={propertyAssignmentRows} />
      )}

      {activeTab === 'history' && (
        <DataTable
          columns={historyColumns}
          rows={assignments}
          emptyTitle="No historical assignment records"
        />
      )}

      {/* Manager Profile Drawer */}
      {selectedManager && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div
            className="fixed inset-0 bg-slate-900/50 backdrop-blur-[1px]"
            onClick={() => setSelectedManager(null)}
            aria-hidden="true"
          />
          <aside
            role="dialog"
            aria-modal="true"
            aria-label={`${selectedManager.name} profile`}
            className="relative z-10 flex h-full w-full max-w-lg flex-col bg-[#F8FAFC] shadow-2xl"
          >
            <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4">
              <div>
                <h2 className="text-base font-semibold text-[#0F172A]">{selectedManager.name}</h2>
                <p className="text-xs text-[#64748B]">{selectedManager.company}</p>
              </div>
              <button
                type="button"
                onClick={() => setSelectedManager(null)}
                className="rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-4">
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2 text-xs">
                <p className="text-sm leading-relaxed text-[#0F172A]">{selectedManager.bio}</p>
                <div className="pt-2 border-t border-[#E2E8F0] space-y-1.5 text-[#64748B]">
                  <p className="flex items-center gap-2">
                    <Mail className="h-3.5 w-3.5" /> {selectedManager.email}
                  </p>
                  <p className="flex items-center gap-2">
                    <Phone className="h-3.5 w-3.5" /> {selectedManager.phone}
                  </p>
                  <p>
                    <strong className="text-[#0F172A]">Certifications:</strong>{' '}
                    {selectedManager.certifications}
                  </p>
                </div>
              </div>

              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-[#64748B]">
                  Assigned Properties (Your Portfolio)
                </h3>
                {selectedManager.activePropertyNames?.length > 0 ? (
                  <ul className="space-y-1.5 text-xs">
                    {selectedManager.activePropertyNames.map((name) => (
                      <li key={name} className="rounded-lg bg-[#F8FAFC] px-3 py-2 font-medium text-[#0F172A]">
                        {name}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-[#64748B]">No active properties assigned yet.</p>
                )}
              </div>

              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2 text-xs">
                <h3 className="font-semibold uppercase tracking-wide text-[#64748B]">
                  30-Day Operational Activity
                </h3>
                <div className="grid grid-cols-2 gap-3 pt-1">
                  <div className="rounded-lg bg-[#F8FAFC] p-3">
                    <p className="text-[#64748B]">Complaints Handled</p>
                    <p className="mt-1 text-lg font-semibold text-[#0F172A]">
                      {selectedManager.activityMetrics?.complaintsProcessed30d || 0}
                    </p>
                  </div>
                  <div className="rounded-lg bg-[#F8FAFC] p-3">
                    <p className="text-[#64748B]">Repairs Coordinated</p>
                    <p className="mt-1 text-lg font-semibold text-[#0F172A]">
                      {selectedManager.activityMetrics?.repairsCoordinated30d || 0}
                    </p>
                  </div>
                </div>
              </div>
            </div>
          </aside>
        </div>
      )}

      {/* Invite Manager Modal */}
      {inviteOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-lg rounded-xl border border-[#E2E8F0] bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] px-5 py-4">
              <h2 className="text-base font-semibold text-[#0F172A]">Invite or Request Property Manager</h2>
              <button
                type="button"
                onClick={() => setInviteOpen(false)}
                className="rounded-md p-1 text-[#64748B] hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={inviteForm.handleSubmit(handleInviteSubmit)} className="p-5 space-y-3.5">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">Full Name *</label>
                  <input
                    type="text"
                    {...inviteForm.register('name')}
                    className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
                  />
                  {inviteForm.formState.errors.name && (
                    <p className="mt-1 text-xs text-[#DC2626]">{inviteForm.formState.errors.name.message}</p>
                  )}
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">Work Email *</label>
                  <input
                    type="email"
                    {...inviteForm.register('email')}
                    className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
                  />
                  {inviteForm.formState.errors.email && (
                    <p className="mt-1 text-xs text-[#DC2626]">{inviteForm.formState.errors.email.message}</p>
                  )}
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">Phone *</label>
                  <input
                    type="text"
                    {...inviteForm.register('phone')}
                    className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
                  />
                  {inviteForm.formState.errors.phone && (
                    <p className="mt-1 text-xs text-[#DC2626]">{inviteForm.formState.errors.phone.message}</p>
                  )}
                </div>
                <div>
                  <label className="block text-xs font-medium text-[#0F172A]">Company *</label>
                  <input
                    type="text"
                    {...inviteForm.register('company')}
                    className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
                  />
                  {inviteForm.formState.errors.company && (
                    <p className="mt-1 text-xs text-[#DC2626]">{inviteForm.formState.errors.company.message}</p>
                  )}
                </div>
              </div>

              <div>
                <label className="block text-xs font-medium text-[#0F172A]">Specialization *</label>
                <input
                  type="text"
                  {...inviteForm.register('specialization')}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-sm"
                />
              </div>

              <div>
                <label className="block text-xs font-medium text-[#0F172A]">
                  Initial Properties (Optional)
                </label>
                <div className="mt-1.5 max-h-32 overflow-y-auto rounded-lg border border-[#E2E8F0] p-2 space-y-1.5">
                  {properties.map((p) => {
                    const checked = invitePropertyIds.includes(p.id);
                    return (
                      <label key={p.id} className="flex items-center gap-2 text-xs text-[#0F172A] cursor-pointer">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() =>
                            setInvitePropertyIds((prev) =>
                              checked ? prev.filter((id) => id !== p.id) : [...prev, p.id]
                            )
                          }
                        />
                        <span>{p.name} ({p.district})</span>
                      </label>
                    );
                  })}
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setInviteOpen(false)}
                  className="rounded-lg border border-[#E2E8F0] px-4 py-2 text-xs font-medium text-[#0F172A]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60"
                >
                  Send Invitation
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Assign / Reassign Property Modal */}
      {assignModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-md rounded-xl border border-[#E2E8F0] bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] px-5 py-4">
              <h2 className="text-base font-semibold text-[#0F172A]">
                {assignModal.isReassign ? 'Reassign Property Manager' : 'Assign Property Manager'}
              </h2>
              <button
                type="button"
                onClick={() => setAssignModal(null)}
                className="rounded-md p-1 text-[#64748B] hover:bg-slate-100"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handleAssignSubmit} className="p-5 space-y-4">
              <div>
                <label className="block text-xs font-medium text-[#0F172A]">Owned Property</label>
                <select
                  value={assignModal.propertyId}
                  onChange={(e) => setAssignModal((prev) => ({ ...prev, propertyId: e.target.value }))}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm"
                >
                  {properties.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-[#0F172A]">Property Manager</label>
                <select
                  value={assignModal.managerId}
                  onChange={(e) => setAssignModal((prev) => ({ ...prev, managerId: e.target.value }))}
                  className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-3 text-sm"
                >
                  {managers.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.name} ({m.company})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-[#0F172A]">
                  Reason / Audit Note
                </label>
                <textarea
                  rows={2}
                  value={assignReason}
                  onChange={(e) => setAssignReason(e.target.value)}
                  placeholder="Previous assignment will be archived in history..."
                  className="mt-1 w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs"
                />
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setAssignModal(null)}
                  className="rounded-lg border border-[#E2E8F0] px-4 py-2 text-xs font-medium text-[#0F172A]"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60"
                >
                  Confirm Assignment
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <ConfirmationDialog
        open={Boolean(removeTarget)}
        title={`Remove ${removeTarget?.managerName} from ${removeTarget?.propertyName}?`}
        description="The assignment will be marked as Removed and preserved permanently in Assignment History."
        confirmLabel="Remove Assignment"
        variant="danger"
        commentRequired
        commentLabel="Removal Reason"
        loading={submitting}
        onCancel={() => setRemoveTarget(null)}
        onConfirm={handleConfirmRemove}
      />
    </div>
  );
}
