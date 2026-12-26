import { useMemo, useState } from 'react';
import {
  Bot,
  CheckCircle2,
  FileText,
  HelpCircle,
  LayoutGrid,
  List,
  RotateCcw,
  ShieldAlert,
  X,
  XCircle,
} from 'lucide-react';
import { Link, useOutletContext, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { ApprovalCard } from '../../components/approvals/ApprovalCard';
import { ConfirmationDialog } from '../../components/common/ConfirmationDialog';
import { DataTable } from '../../components/common/DataTable';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { FilterDropdown } from '../../components/common/FilterDropdown';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { SearchInput } from '../../components/common/SearchInput';
import { StatusBadge } from '../../components/common/StatusBadge';
import { TierBadge } from '../../components/common/TierBadge';
import {
  APPROVAL_TYPES,
  TIER_CONFIG,
} from '../../constants/domain';
import { useAuth } from '../../context/useAuth';
import { useAsyncData } from '../../hooks/useAsyncData';
import { approvalService } from '../../services/approvalService';
import { propertyService } from '../../services/propertyService';
import { formatCurrency, formatDate, formatDateTime } from '../../utils/formatters';

export function ApprovalsPage() {
  const { user } = useAuth();
  const outletCtx = useOutletContext();
  const [searchParams, setSearchParams] = useSearchParams();
  const { data: approvals, loading, error, refetch } = useAsyncData(
    () => approvalService.getApprovals(),
    []
  );
  const { data: properties } = useAsyncData(
    () => propertyService.getProperties(),
    []
  );

  const selectedParamId = searchParams.get('selected');
  const [statusTab, setStatusTab] = useState(selectedParamId ? 'all' : 'pending');
  const [search, setSearch] = useState('');
  const [propertyId, setPropertyId] = useState('all');
  const [requestType, setRequestType] = useState('all');
  const [priority, setPriority] = useState('all');
  const [page, setPage] = useState(1);
  const [viewMode, setViewMode] = useState('table');
  const [manualSelectedId, setManualSelectedId] = useState(null);
  const [pendingAction, setPendingAction] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  const activeApprovalId = manualSelectedId || selectedParamId;
  const selectedApproval = useMemo(() => {
    if (!activeApprovalId || !approvals) return null;
    return approvals.find((a) => a.id === activeApprovalId) || null;
  }, [activeApprovalId, approvals]);

  const openApprovalDetail = (approval) => {
    setManualSelectedId(approval.id);
    if (selectedParamId) {
      setSearchParams({});
    }
  };

  const closeApprovalDetail = () => {
    setManualSelectedId(null);
    if (selectedParamId) {
      setSearchParams({});
    }
  };

  const counts = useMemo(() => {
    const list = approvals || [];
    return {
      all: list.length,
      pending: list.filter((a) => a.status === 'pending').length,
      more_info_requested: list.filter((a) => a.status === 'more_info_requested').length,
      approved: list.filter((a) => a.status === 'approved').length,
      rejected: list.filter((a) => a.status === 'rejected').length,
    };
  }, [approvals]);

  const filteredApprovals = useMemo(() => {
    if (!approvals) return [];
    const q = search.trim().toLowerCase();
    return approvals.filter((a) => {
      const okTab = statusTab === 'all' || a.status === statusTab;
      const okProp = propertyId === 'all' || a.propertyId === propertyId;
      const okType = requestType === 'all' || a.requestType === requestType;
      const okPriority = priority === 'all' || a.priority === priority;
      const okSearch =
        !q ||
        a.id.toLowerCase().includes(q) ||
        a.title.toLowerCase().includes(q) ||
        a.propertyName.toLowerCase().includes(q) ||
        a.relatedComplaintId.toLowerCase().includes(q) ||
        a.requestedBy.toLowerCase().includes(q);
      return okTab && okProp && okType && okPriority && okSearch;
    });
  }, [approvals, statusTab, propertyId, requestType, priority, search]);

  const handleActionConfirm = async (comment) => {
    if (!pendingAction) return;
    setSubmitting(true);
    try {
      await approvalService.submitApprovalDecision(pendingAction.item.id, {
        decision: pendingAction.decision,
        comment,
      });

      const msgMap = {
        approved: `Approved ${pendingAction.item.id}`,
        rejected: `Rejected ${pendingAction.item.id}`,
        more_info_requested: `Requested additional information for ${pendingAction.item.id}`,
      };
      toast.success(msgMap[pendingAction.decision] || 'Approval updated');

      setPendingAction(null);
      await refetch();
      outletCtx?.refreshShellMetadata?.();
    } catch (err) {
      toast.error(err?.message || 'Failed to record approval decision.');
    } finally {
      setSubmitting(false);
    }
  };

  const clearFilters = () => {
    setSearch('');
    setPropertyId('all');
    setRequestType('all');
    setPriority('all');
    setStatusTab('all');
    setPage(1);
    setSearchParams({});
  };

  const columns = [
    {
      key: 'id',
      label: 'Request ID',
      render: (row) => <span className="font-semibold text-[#2563EB] whitespace-nowrap">{row.id}</span>,
    },
    {
      key: 'requestType',
      label: 'Request Type',
      render: (row) => (
        <span className="whitespace-nowrap text-xs font-medium text-[#0F172A]">
          {APPROVAL_TYPES[row.requestType] || row.requestType}
        </span>
      ),
    },
    { key: 'propertyName', label: 'Property', cellClassName: 'whitespace-nowrap' },
    {
      key: 'relatedComplaintId',
      label: 'Complaint',
      render: (row) => (
        <Link
          to={`/owner/complaints/${row.relatedComplaintId}`}
          onClick={(e) => e.stopPropagation()}
          className="font-medium text-[#2563EB] hover:underline whitespace-nowrap"
        >
          {row.relatedComplaintId}
        </Link>
      ),
    },
    { key: 'requestedBy', label: 'Requested By', cellClassName: 'max-w-[180px] truncate' },
    {
      key: 'estimatedAmount',
      label: 'Amount',
      render: (row) => (
        <span className="font-semibold text-[#0F172A] whitespace-nowrap tabular-nums">
          {formatCurrency(row.estimatedAmount)}
        </span>
      ),
    },
    {
      key: 'priority',
      label: 'Priority',
      render: (row) => <TierBadge tier={row.priority} compact />,
    },
    {
      key: 'requestedAt',
      label: 'Requested Date',
      render: (row) => <span className="whitespace-nowrap text-[#64748B]">{formatDate(row.requestedAt)}</span>,
    },
    {
      key: 'status',
      label: 'Status',
      render: (row) => <StatusBadge status={row.status} />,
    },
    {
      key: 'actions',
      label: 'Actions',
      render: (row) => (
        <div className="flex items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
          <button
            type="button"
            onClick={() => openApprovalDetail(row)}
            className="rounded-md border border-[#E2E8F0] bg-white px-2.5 py-1 text-xs font-medium text-[#0F172A] hover:bg-slate-50"
          >
            Review
          </button>
          {['pending', 'more_info_requested'].includes(row.status) && (
            <button
              type="button"
              onClick={() => setPendingAction({ item: row, decision: 'approved' })}
              className="rounded-md bg-[#2563EB] px-2.5 py-1 text-xs font-medium text-white hover:bg-[#1D4ED8]"
            >
              Approve
            </button>
          )}
        </div>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Approvals Management"
        subtitle="Review repair quotations, additional scopes, and emergency authorizations before execution."
        actions={
          <div className="inline-flex rounded-lg border border-[#E2E8F0] bg-white p-1">
            <button
              type="button"
              onClick={() => setViewMode('table')}
              className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium ${
                viewMode === 'table'
                  ? 'bg-[#2563EB] text-white'
                  : 'text-[#64748B] hover:text-[#0F172A]'
              }`}
            >
              <List className="h-3.5 w-3.5" />
              Table
            </button>
            <button
              type="button"
              onClick={() => setViewMode('cards')}
              className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium ${
                viewMode === 'cards'
                  ? 'bg-[#2563EB] text-white'
                  : 'text-[#64748B] hover:text-[#0F172A]'
              }`}
            >
              <LayoutGrid className="h-3.5 w-3.5" />
              Cards
            </button>
          </div>
        }
      />

      {/* Emergency Safety Policy & Threshold Banner */}
      <div className="flex flex-col gap-2 rounded-xl border border-amber-200 bg-amber-50/70 p-4 text-xs text-amber-950 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-2.5">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-[#D97706]" />
          <p className="leading-relaxed">
            <strong>Emergency Safety Actions Bypass Ordinary Approvals:</strong> Tier 1 life-safety isolation and containment actions proceed immediately and are never blocked waiting for owner sign-off. Current owner threshold for major repairs:{' '}
            <strong>{formatCurrency(user?.approvalThresholdAed ?? 5000)}</strong>.
          </p>
        </div>
        <Link
          to="/owner/settings"
          className="shrink-0 font-semibold text-[#2563EB] hover:underline"
        >
          Configure Threshold
        </Link>
      </div>

      {/* Status Tabs */}
      <div className="flex flex-wrap gap-2">
        {[
          { key: 'pending', label: `Pending (${counts.pending})` },
          { key: 'more_info_requested', label: `More Info (${counts.more_info_requested})` },
          { key: 'approved', label: `Approved (${counts.approved})` },
          { key: 'rejected', label: `Rejected (${counts.rejected})` },
          { key: 'all', label: `All (${counts.all})` },
        ].map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => {
              setStatusTab(tab.key);
              setPage(1);
            }}
            className={`rounded-lg border px-3.5 py-1.5 text-xs font-semibold transition-colors ${
              statusTab === tab.key
                ? 'border-[#2563EB] bg-[#2563EB] text-white'
                : 'border-[#E2E8F0] bg-white text-[#64748B] hover:text-[#0F172A]'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* Filters */}
      <div className="grid grid-cols-1 gap-3 rounded-xl border border-[#E2E8F0] bg-white p-4 shadow-xs sm:grid-cols-2 lg:grid-cols-5">
        <div className="sm:col-span-2 flex flex-col justify-end">
          <SearchInput
            value={search}
            onChange={(v) => {
              setSearch(v);
              setPage(1);
            }}
            placeholder="Search request ID, complaint, property, or technician..."
            ariaLabel="Search approvals"
          />
        </div>
        <FilterDropdown
          label="Property"
          value={propertyId}
          onChange={(v) => {
            setPropertyId(v);
            setPage(1);
          }}
          options={(properties || []).map((p) => ({ value: p.id, label: p.name }))}
        />
        <FilterDropdown
          label="Request Type"
          value={requestType}
          onChange={(v) => {
            setRequestType(v);
            setPage(1);
          }}
          options={Object.entries(APPROVAL_TYPES).map(([k, v]) => ({ value: k, label: v }))}
        />
        <div className="flex items-end gap-2">
          <FilterDropdown
            label="Priority"
            value={priority}
            onChange={(v) => {
              setPriority(v);
              setPage(1);
            }}
            options={Object.values(TIER_CONFIG).map((t) => ({ value: t.key, label: t.label }))}
            className="flex-1"
          />
          <button
            type="button"
            onClick={clearFilters}
            title="Reset filters"
            className="inline-flex h-9 items-center justify-center rounded-lg border border-[#E2E8F0] bg-white px-2.5 text-[#64748B] hover:bg-slate-50 hover:text-[#0F172A]"
          >
            <RotateCcw className="h-4 w-4" />
          </button>
        </div>
      </div>

      {loading ? (
        <LoadingSkeleton variant="table" count={6} />
      ) : error ? (
        <ErrorState title="Unable to load approvals" message={error} onRetry={refetch} />
      ) : viewMode === 'cards' ? (
        filteredApprovals.length === 0 ? (
          <EmptyState title="No approval requests match your filters" />
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {filteredApprovals.map((item) => (
              <ApprovalCard
                key={item.id}
                approval={item}
                onReview={openApprovalDetail}
                onAction={(apr, decision) => setPendingAction({ item: apr, decision })}
              />
            ))}
          </div>
        )
      ) : (
        <DataTable
          columns={columns}
          rows={filteredApprovals}
          onRowClick={(row) => openApprovalDetail(row)}
          page={page}
          pageSize={8}
          onPageChange={setPage}
        />
      )}

      {/* Approval Detail Modal / Drawer */}
      {selectedApproval && (
        <div className="fixed inset-0 z-40 flex justify-end">
          <div
            className="fixed inset-0 bg-slate-900/50 backdrop-blur-[1px]"
            onClick={closeApprovalDetail}
            aria-hidden="true"
          />
          <aside
            role="dialog"
            aria-modal="true"
            aria-label={`Approval request ${selectedApproval.id}`}
            className="relative z-10 flex h-full w-full max-w-2xl flex-col bg-[#F8FAFC] shadow-2xl"
          >
            <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4">
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-xs font-bold text-[#2563EB]">{selectedApproval.id}</span>
                  <StatusBadge status={selectedApproval.status} />
                  <TierBadge tier={selectedApproval.priority} compact />
                </div>
                <h2 className="mt-1 text-base font-semibold text-[#0F172A]">
                  {selectedApproval.title}
                </h2>
              </div>
              <button
                type="button"
                onClick={closeApprovalDetail}
                aria-label="Close approval details"
                className="rounded-lg p-1.5 text-[#64748B] hover:bg-slate-100 hover:text-[#0F172A]"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-5">
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-3">
                <div className="flex flex-wrap justify-between gap-2 text-xs text-[#64748B]">
                  <span>Property: <strong className="text-[#0F172A]">{selectedApproval.propertyName}</strong></span>
                  <span>
                    Complaint:{' '}
                    <Link
                      to={`/owner/complaints/${selectedApproval.relatedComplaintId}`}
                      className="font-semibold text-[#2563EB] hover:underline"
                    >
                      {selectedApproval.relatedComplaintId}
                    </Link>
                  </span>
                </div>
                <p className="text-sm leading-relaxed text-[#0F172A]">
                  {selectedApproval.description}
                </p>
              </div>

              {/* Cost Breakdown */}
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2.5">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-[#64748B]">
                  Repair Estimate Breakdown
                </h3>
                {selectedApproval.costBreakdown && (
                  <div className="space-y-1.5 text-xs">
                    <div className="flex justify-between">
                      <span className="text-[#64748B]">Materials & OEM Parts</span>
                      <span className="font-medium text-[#0F172A]">
                        {formatCurrency(selectedApproval.costBreakdown.materials)}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-[#64748B]">Technician Labor</span>
                      <span className="font-medium text-[#0F172A]">
                        {formatCurrency(selectedApproval.costBreakdown.labor)}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-[#64748B]">UAE VAT (5%)</span>
                      <span className="font-medium text-[#0F172A]">
                        {formatCurrency(selectedApproval.costBreakdown.vat5Percent)}
                      </span>
                    </div>
                  </div>
                )}
                <div className="flex justify-between border-t border-[#E2E8F0] pt-2 text-sm font-semibold text-[#0F172A]">
                  <span>Total Requested Amount</span>
                  <span>{formatCurrency(selectedApproval.estimatedAmount)}</span>
                </div>
              </div>

              {/* Technician Notes & AI Recommendation */}
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-[#64748B]">
                  Technician Notes
                </h3>
                <p className="text-xs leading-relaxed text-[#0F172A]">
                  {selectedApproval.technicianNotes || 'No additional notes provided.'}
                </p>
              </div>

              {selectedApproval.aiRecommendation && (
                <div className="rounded-xl border border-blue-200 bg-blue-50/50 p-4 space-y-1.5">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-[#2563EB]">
                    <Bot className="h-4 w-4" />
                    PROPVERSE AI Recommendation
                  </div>
                  <p className="text-xs leading-relaxed text-[#0F172A]">
                    {selectedApproval.aiRecommendation}
                  </p>
                </div>
              )}

              {/* Supporting Docs */}
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-[#64748B]">
                  Supporting Documents ({selectedApproval.documents?.length || 0})
                </h3>
                {selectedApproval.documents?.length > 0 ? (
                  <div className="space-y-2">
                    {selectedApproval.documents.map((doc) => (
                      <div
                        key={doc.name}
                        className="flex items-center justify-between rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] px-3 py-2 text-xs"
                      >
                        <span className="inline-flex items-center gap-2 font-medium text-[#0F172A]">
                          <FileText className="h-4 w-4 text-[#2563EB]" />
                          {doc.name}
                        </span>
                        <span className="text-[#64748B]">{doc.size}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-[#64748B]">No documents attached.</p>
                )}
              </div>

              {/* Approval History */}
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-[#64748B]">
                  Approval History
                </h3>
                <div className="space-y-2.5">
                  {(selectedApproval.history || []).map((entry, idx) => (
                    <div key={idx} className="border-l-2 border-[#2563EB]/40 pl-3 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[#0F172A]">{entry.action}</span>
                        <span className="text-[11px] text-[#64748B]">
                          {formatDateTime(entry.timestamp)}
                        </span>
                      </div>
                      <p className="text-[#64748B]">
                        By <strong className="text-[#0F172A]">{entry.actor}</strong>: {entry.comment}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            </div>

            {['pending', 'more_info_requested'].includes(selectedApproval.status) && (
              <div className="flex flex-wrap items-center justify-end gap-2.5 border-t border-[#E2E8F0] bg-white px-5 py-4">
                <button
                  type="button"
                  onClick={() =>
                    setPendingAction({
                      item: selectedApproval,
                      decision: 'more_info_requested',
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-semibold text-[#0F172A] hover:bg-slate-50"
                >
                  <HelpCircle className="h-4 w-4 text-[#64748B]" />
                  Request More Info
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setPendingAction({
                      item: selectedApproval,
                      decision: 'rejected',
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg border border-red-200 bg-white px-3.5 py-2 text-xs font-semibold text-[#DC2626] hover:bg-red-50"
                >
                  <XCircle className="h-4 w-4" />
                  Reject
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setPendingAction({
                      item: selectedApproval,
                      decision: 'approved',
                    })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8]"
                >
                  <CheckCircle2 className="h-4 w-4" />
                  Approve Request
                </button>
              </div>
            )}
          </aside>
        </div>
      )}

      <ConfirmationDialog
        open={Boolean(pendingAction)}
        title={
          pendingAction?.decision === 'approved'
            ? `Confirm Approval — ${pendingAction?.item?.id}`
            : pendingAction?.decision === 'rejected'
              ? `Confirm Rejection — ${pendingAction?.item?.id}`
              : `Request More Information — ${pendingAction?.item?.id}`
        }
        description={
          pendingAction
            ? `${pendingAction.item.title} (${formatCurrency(pendingAction.item.estimatedAmount)})`
            : ''
        }
        confirmLabel={
          pendingAction?.decision === 'approved'
            ? 'Approve'
            : pendingAction?.decision === 'rejected'
              ? 'Reject Request'
              : 'Send Info Request'
        }
        variant={
          pendingAction?.decision === 'rejected'
            ? 'danger'
            : pendingAction?.decision === 'more_info_requested'
              ? 'warning'
              : 'primary'
        }
        commentRequired={pendingAction?.decision !== 'approved'}
        commentLabel={
          pendingAction?.decision === 'approved'
            ? 'Owner Approval Note (Optional)'
            : pendingAction?.decision === 'rejected'
              ? 'Rejection Reason (Required)'
              : 'Clarification Needed (Required)'
        }
        loading={submitting}
        onCancel={() => setPendingAction(null)}
        onConfirm={handleActionConfirm}
      />
    </div>
  );
}
