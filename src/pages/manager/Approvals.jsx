import { useMemo, useState } from 'react';
import { zodResolver } from '@hookform/resolvers/zod';
import { FileText, Plus, RefreshCw, ShieldAlert, X } from 'lucide-react';
import { useForm } from 'react-hook-form';
import { Link, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { z } from 'zod';
import { ConfirmationDialog } from '../../components/common/ConfirmationDialog';
import { DataTable } from '../../components/common/DataTable';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { StatusBadge } from '../../components/common/StatusBadge';
import { APPROVAL_TYPES } from '../../constants/domain';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerApprovalService } from '../../services/managerApprovalService';
import { managerPropertyService } from '../../services/managerPropertyService';
import { formatCurrency, formatDate } from '../../utils/formatters';

const approvalSchema = z.object({
  propertyId: z.string().min(1, 'Select a property.'),
  requestType: z.string().min(1),
  title: z.string().trim().min(4, 'Title is required.'),
  description: z.string().trim().min(8, 'Explanation is required.'),
  requestedAmount: z.coerce.number().min(0).optional(),
  relatedComplaintId: z.string().trim().optional(),
  relatedRepairId: z.string().trim().optional(),
  technicianQuotationRef: z.string().trim().optional(),
  documentName: z.string().trim().optional(),
});

export function Approvals() {
  const [searchParams] = useSearchParams();
  const { data: approvals, loading, error, refetch } = useAsyncData(() => managerApprovalService.getApprovals(), []);
  const { data: properties } = useAsyncData(() => managerPropertyService.getAssignedProperties(), []);

  const [statusTab, setStatusTab] = useState('all');
  const [createOpen, setCreateOpen] = useState(Boolean(searchParams.get('complaintId')));
  const [selected, setSelected] = useState(null);
  const [resubmitTarget, setResubmitTarget] = useState(null);
  const [busy, setBusy] = useState(false);

  const form = useForm({
    resolver: zodResolver(approvalSchema),
    defaultValues: {
      propertyId: searchParams.get('propertyId') || '',
      requestType: 'major_repair_approval',
      title: '',
      description: '',
      requestedAmount: 0,
      relatedComplaintId: searchParams.get('complaintId') || '',
      relatedRepairId: searchParams.get('repairId') || '',
      technicianQuotationRef: '',
      documentName: '',
    },
  });

  const filtered = useMemo(
    () => (approvals || []).filter((a) => statusTab === 'all' || a.status === statusTab),
    [approvals, statusTab]
  );

  const handleCreate = async (values) => {
    setBusy(true);
    try {
      await managerApprovalService.createApprovalRequest(values);
      toast.success('Approval request sent to Property Owner');
      form.reset();
      setCreateOpen(false);
      await refetch();
    } catch (err) {
      toast.error(err?.message);
    } finally {
      setBusy(false);
    }
  };

  const handleResubmit = async (explanation) => {
    if (!resubmitTarget) return;
    setBusy(true);
    try {
      await managerApprovalService.resubmitAfterClarification(resubmitTarget.id, explanation);
      toast.success('Clarification submitted back to Property Owner');
      setResubmitTarget(null);
      setSelected(null);
      await refetch();
    } catch (err) {
      toast.error(err?.message);
    } finally {
      setBusy(false);
    }
  };

  const columns = [
    { key: 'id', label: 'Request ID', render: (r) => <span className="font-semibold text-[#2563EB] whitespace-nowrap">{r.id}</span> },
    { key: 'propertyName', label: 'Property', cellClassName: 'whitespace-nowrap' },
    { key: 'ownerName', label: 'Owner', cellClassName: 'whitespace-nowrap' },
    { key: 'relatedComplaintId', label: 'Complaint', render: (r) => r.relatedComplaintId ? <Link to={`/manager/complaints/${r.relatedComplaintId}`} onClick={(e) => e.stopPropagation()} className="text-[#2563EB] hover:underline">{r.relatedComplaintId}</Link> : '—' },
    { key: 'requestType', label: 'Request Type', render: (r) => APPROVAL_TYPES[r.requestType] || r.requestType },
    { key: 'title', label: 'Description', render: (r) => <p className="max-w-xs truncate font-medium">{r.title}</p> },
    { key: 'requestedAmount', label: 'Amount', render: (r) => <span className="whitespace-nowrap font-semibold">{r.requestedAmount ? formatCurrency(r.requestedAmount) : '—'}</span> },
    { key: 'submittedAt', label: 'Submitted', render: (r) => <span className="whitespace-nowrap text-[#64748B]">{formatDate(r.submittedAt)}</span> },
    { key: 'status', label: 'Status', render: (r) => <StatusBadge status={r.status} /> },
    {
      key: 'actions',
      label: 'Actions',
      render: (r) => (
        <button type="button" onClick={(e) => { e.stopPropagation(); setSelected(r); }} className="rounded border border-[#E2E8F0] px-2.5 py-1 text-xs font-medium hover:bg-slate-50">
          View
        </button>
      ),
    },
  ];

  if (loading) return <LoadingSkeleton variant="table" count={6} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Owner Approval Requests"
        subtitle="Submit major repairs, threshold-exceeding requests, and asset replacements to the Property Owner. Managers cannot self-approve owner requests."
        actions={
          <button type="button" onClick={() => setCreateOpen(true)} className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#1D4ED8]">
            <Plus className="h-4 w-4" /> New Approval Request
          </button>
        }
      />

      <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50/70 p-4 text-xs text-amber-950">
        <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-[#D97706]" />
        <p><strong>Emergency Safety Rule:</strong> Tier 1 emergency containment and isolation procedures must <strong>never</strong> be delayed waiting for ordinary approval workflows.</p>
      </div>

      <div className="flex flex-wrap gap-2">
        {['all', 'pending', 'more_info_requested', 'approved', 'rejected'].map((tab) => (
          <button key={tab} type="button" onClick={() => setStatusTab(tab)} className={`rounded-lg border px-3 py-1.5 text-xs font-semibold capitalize ${statusTab === tab ? 'border-[#2563EB] bg-[#2563EB] text-white' : 'border-[#E2E8F0] bg-white text-[#64748B]'}`}>
            {tab.replace(/_/g, ' ')}
          </button>
        ))}
      </div>

      <DataTable columns={columns} rows={filtered} onRowClick={setSelected} />

      {selected && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div className="fixed inset-0 bg-slate-900/50" onClick={() => setSelected(null)} />
          <aside className="relative z-10 flex h-full w-full max-w-lg flex-col bg-[#F8FAFC] shadow-2xl">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] bg-white px-5 py-4">
              <div><div className="flex items-center gap-2"><span className="text-xs font-bold text-[#2563EB]">{selected.id}</span><StatusBadge status={selected.status} /></div><h2 className="mt-1 text-base font-semibold text-[#0F172A]">{selected.title}</h2></div>
              <button type="button" onClick={() => setSelected(null)}><X className="h-5 w-5 text-[#64748B]" /></button>
            </div>
            <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <p><strong>Property:</strong> {selected.propertyName} (Owner: {selected.ownerName})</p>
                <p><strong>Type:</strong> {APPROVAL_TYPES[selected.requestType] || selected.requestType}</p>
                <p><strong>Requested Amount:</strong> {selected.requestedAmount ? formatCurrency(selected.requestedAmount) : '—'}</p>
                <p><strong>Quotation Ref:</strong> {selected.technicianQuotationRef || '—'}</p>
                <p className="pt-2 text-sm text-[#0F172A] whitespace-pre-line">{selected.description}</p>
              </div>
              {selected.bypassSafetyNote && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">{selected.bypassSafetyNote}</div>
              )}
              {selected.ownerComment && (
                <div className="rounded-xl border border-blue-200 bg-blue-50/50 p-4">
                  <p className="font-semibold text-[#1D4ED8]">Owner Comment</p>
                  <p className="mt-1 text-[#0F172A]">{selected.ownerComment}</p>
                </div>
              )}
              <div className="rounded-xl border border-[#E2E8F0] bg-white p-4 space-y-2">
                <p className="font-semibold uppercase text-[#64748B]">Supporting Documents</p>
                {selected.documents?.length ? selected.documents.map((doc) => (
                  <p key={doc} className="inline-flex items-center gap-1.5 mr-3 font-medium"><FileText className="h-3.5 w-3.5 text-[#2563EB]" />{doc}</p>
                )) : <p className="text-[#64748B]">None attached.</p>}
              </div>
              {selected.status === 'more_info_requested' && (
                <button type="button" onClick={() => setResubmitTarget(selected)} className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-[#2563EB] py-2.5 text-xs font-semibold text-white hover:bg-[#1D4ED8]">
                  <RefreshCw className="h-4 w-4" /> Resubmit With Clarification
                </button>
              )}
              <p className="text-center text-[11px] text-[#64748B]">Approval & rejection decisions are restricted strictly to the Property Owner.</p>
            </div>
          </aside>
        </div>
      )}

      {createOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-lg rounded-xl border border-[#E2E8F0] bg-white shadow-xl">
            <div className="flex items-center justify-between border-b border-[#E2E8F0] px-5 py-4">
              <h2 className="text-base font-semibold text-[#0F172A]">Submit Owner Approval Request</h2>
              <button type="button" onClick={() => setCreateOpen(false)}><X className="h-4 w-4 text-[#64748B]" /></button>
            </div>
            <form onSubmit={form.handleSubmit(handleCreate)} className="p-5 space-y-3 text-xs">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block font-medium text-[#0F172A]">Assigned Property *</label>
                  <select {...form.register('propertyId')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-2.5 text-xs">
                    <option value="">Select property...</option>
                    {(properties || []).map((p) => <option key={p.id} value={p.id}>{p.name} ({p.ownerName})</option>)}
                  </select>
                  {form.formState.errors.propertyId && <p className="mt-1 text-[#DC2626]">{form.formState.errors.propertyId.message}</p>}
                </div>
                <div>
                  <label className="block font-medium text-[#0F172A]">Request Type</label>
                  <select {...form.register('requestType')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] bg-white px-2.5 text-xs">
                    {Object.entries(APPROVAL_TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </select>
                </div>
              </div>
              <div>
                <label className="block font-medium text-[#0F172A]">Request Title *</label>
                <input type="text" {...form.register('title')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-3 text-xs" />
                {form.formState.errors.title && <p className="mt-1 text-[#DC2626]">{form.formState.errors.title.message}</p>}
              </div>
              <div>
                <label className="block font-medium text-[#0F172A]">Justification & Scope *</label>
                <textarea rows={3} {...form.register('description')} className="mt-1 w-full rounded-lg border border-[#E2E8F0] px-3 py-2 text-xs" />
                {form.formState.errors.description && <p className="mt-1 text-[#DC2626]">{form.formState.errors.description.message}</p>}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="block font-medium text-[#0F172A]">Amount (AED, optional)</label>
                  <input type="number" {...form.register('requestedAmount')} className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs" />
                </div>
                <div>
                  <label className="block font-medium text-[#0F172A]">Quotation Ref</label>
                  <input type="text" {...form.register('technicianQuotationRef')} placeholder="QT-2026-..." className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs" />
                </div>
                <div>
                  <label className="block font-medium text-[#0F172A]">Supporting Doc Name</label>
                  <input type="text" {...form.register('documentName')} placeholder="Quote.pdf" className="mt-1 h-9 w-full rounded-lg border border-[#E2E8F0] px-2.5 text-xs" />
                </div>
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button type="button" onClick={() => setCreateOpen(false)} className="rounded-lg border border-[#E2E8F0] px-3.5 py-2 font-medium">Cancel</button>
                <button type="submit" disabled={busy} className="rounded-lg bg-[#2563EB] px-4 py-2 font-semibold text-white">Submit Request</button>
              </div>
            </form>
          </div>
        </div>
      )}

      <ConfirmationDialog
        open={Boolean(resubmitTarget)}
        title={`Resubmit ${resubmitTarget?.id}`}
        description="Provide the clarification requested by the Property Owner."
        confirmLabel="Resubmit Request"
        commentRequired
        commentLabel="Clarification Details"
        loading={busy}
        onCancel={() => setResubmitTarget(null)}
        onConfirm={handleResubmit}
      />
    </div>
  );
}
