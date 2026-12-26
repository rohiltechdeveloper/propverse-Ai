import { useMemo, useState } from 'react';
import { Bell, CheckCheck } from 'lucide-react';
import { useNavigate, useOutletContext } from 'react-router-dom';
import { toast } from 'sonner';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { PendingInvitationsBanner } from '../../components/manager/properties/PendingInvitationsBanner';
import { useAsyncData } from '../../hooks/useAsyncData';
import { managerPropertyService } from '../../services/managerPropertyService';
import { managerService } from '../../services/managerService';
import { cn, formatRelativeTime } from '../../utils/formatters';

export function Notifications() {
  const navigate = useNavigate();
  const outletCtx = useOutletContext();
  const { data: notifications, loading, error, refetch } = useAsyncData(() => managerService.getNotifications(), []);
  const { data: invitations, refetch: refetchInvitations } = useAsyncData(() => managerPropertyService.getInvitations(), []);
  const [filter, setFilter] = useState('all');

  const filtered = useMemo(() => {
    const list = notifications || [];
    if (filter === 'unread') return list.filter((n) => !n.read);
    if (filter === 'critical') return list.filter((n) => n.type === 'critical');
    if (filter === 'ai') return list.filter((n) => n.type === 'ai');
    if (filter === 'owner') return list.filter((n) => n.type === 'owner');
    return list;
  }, [notifications, filter]);

  const unread = (notifications || []).filter((n) => !n.read).length;

  const handleOpen = async (n) => {
    if (!n.read) {
      await managerService.markNotificationRead(n.id);
      await refetch();
      outletCtx?.refreshShellData?.();
    }
    if (n.route) navigate(n.route);
  };

  if (loading) return <LoadingSkeleton variant="table" count={5} />;
  if (error) return <ErrorState message={error} onRetry={refetch} />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Notifications"
        subtitle={`${unread} unread operational alert${unread === 1 ? '' : 's'}.`}
        actions={unread > 0 ? (
          <button
            type="button"
            onClick={async () => {
              await managerService.markAllNotificationsRead();
              toast.success('All notifications marked read');
              await refetch();
              outletCtx?.refreshShellData?.();
            }}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-semibold text-[#2563EB]"
          >
            <CheckCheck className="h-4 w-4" /> Mark All Read
          </button>
        ) : null}
      />

      <PendingInvitationsBanner
        invitations={invitations || []}
        onResponded={async () => {
          await Promise.all([refetchInvitations(), refetch()]);
          outletCtx?.refreshShellData?.();
        }}
      />

      <div className="flex flex-wrap gap-2">
        {[
          { k: 'all', l: `All (${(notifications || []).length})` },
          { k: 'unread', l: `Unread (${unread})` },
          { k: 'critical', l: 'Critical' },
          { k: 'ai', l: 'AI Alerts' },
          { k: 'owner', l: 'Owner Updates' },
        ].map((t) => (
          <button key={t.k} type="button" onClick={() => setFilter(t.k)} className={`rounded-lg border px-3 py-1.5 text-xs font-semibold ${filter === t.k ? 'border-[#2563EB] bg-[#2563EB] text-white' : 'border-[#E2E8F0] bg-white text-[#64748B]'}`}>{t.l}</button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <EmptyState icon={Bell} title="No notifications in this filter" />
      ) : (
        <div className="divide-y divide-[#E2E8F0] overflow-hidden rounded-xl border border-[#E2E8F0] bg-white shadow-xs">
          {filtered.map((n) => (
            <button key={n.id} type="button" onClick={() => handleOpen(n)} className={cn('flex w-full items-start gap-3 px-5 py-4 text-left hover:bg-slate-50', !n.read && 'bg-blue-50/35')}>
              <span className={cn('mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full', n.type === 'critical' ? 'bg-[#DC2626]' : n.type === 'ai' ? 'bg-[#2563EB]' : 'bg-[#F59E0B]')} />
              <div className="min-w-0 flex-1">
                <div className="flex justify-between gap-2"><p className="text-sm font-semibold text-[#0F172A]">{n.title}</p><span className="text-xs text-[#64748B]">{formatRelativeTime(n.timestamp)}</span></div>
                <p className="mt-0.5 text-xs text-[#64748B]">{n.message}</p>
              </div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
