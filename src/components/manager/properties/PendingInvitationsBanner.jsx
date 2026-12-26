import { useState } from 'react';
import { Building2, Check, Loader2, MailCheck, X } from 'lucide-react';
import { toast } from 'sonner';
import { managerPropertyService } from '../../../services/managerPropertyService';
import { formatDate } from '../../../utils/formatters';

export function PendingInvitationsBanner({ invitations = [], onResponded }) {
  const [busyId, setBusyId] = useState('');

  if (!invitations.length) return null;

  const handleRespond = async (inv, status) => {
    setBusyId(`${inv.id}:${status}`);
    try {
      await managerPropertyService.respondToInvitation(inv.id, status);
      if (status === 'active') {
        toast.success(`Accepted invitation for ${inv.propertyName}`);
      } else {
        toast.info(`Declined invitation for ${inv.propertyName}`);
      }
      await onResponded?.();
    } catch (err) {
      toast.error(err?.message || 'Unable to update invitation.');
    } finally {
      setBusyId('');
    }
  };

  return (
    <section
      aria-label="Pending property management invitations"
      className="rounded-xl border border-blue-200 bg-blue-50/60 p-4 shadow-xs space-y-3"
    >
      <div className="flex items-center gap-2">
        <MailCheck className="h-4 w-4 text-[#2563EB]" />
        <h2 className="text-sm font-semibold text-[#0F172A]">
          Pending Property Invitations ({invitations.length})
        </h2>
      </div>

      <div className="space-y-2.5">
        {invitations.map((inv) => {
          const accepting = busyId === `${inv.id}:active`;
          const declining = busyId === `${inv.id}:declined`;
          const rowBusy = accepting || declining;
          return (
            <div
              key={inv.id}
              className="flex flex-col gap-3 rounded-lg border border-blue-200 bg-white p-3.5 sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex items-start gap-3 min-w-0">
                <span className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-[#2563EB]">
                  <Building2 className="h-4 w-4" />
                </span>
                <div className="min-w-0">
                  <p className="text-sm font-semibold text-[#0F172A]">
                    {inv.propertyName}{' '}
                    <span className="ml-1 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-[#64748B]">
                      ID #{inv.propertyId}
                    </span>
                  </p>
                  <p className="text-xs text-[#64748B]">
                    Invited by <strong className="text-[#0F172A]">{inv.ownerName}</strong>
                    {inv.assignedAt ? ` · ${formatDate(inv.assignedAt)}` : ''}
                  </p>
                  {inv.notes && (
                    <p className="mt-1 text-xs text-[#475569] italic">&ldquo;{inv.notes}&rdquo;</p>
                  )}
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-2">
                <button
                  type="button"
                  disabled={rowBusy}
                  onClick={() => handleRespond(inv, 'declined')}
                  className="inline-flex items-center gap-1 rounded-lg border border-[#E2E8F0] bg-white px-3 py-1.5 text-xs font-semibold text-[#64748B] hover:border-red-200 hover:bg-red-50 hover:text-[#DC2626] disabled:opacity-60"
                >
                  {declining ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <X className="h-3.5 w-3.5" />}
                  Decline
                </button>
                <button
                  type="button"
                  disabled={rowBusy}
                  onClick={() => handleRespond(inv, 'active')}
                  className="inline-flex items-center gap-1 rounded-lg bg-[#2563EB] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#1D4ED8] disabled:opacity-60"
                >
                  {accepting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Check className="h-3.5 w-3.5" />}
                  Accept
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
