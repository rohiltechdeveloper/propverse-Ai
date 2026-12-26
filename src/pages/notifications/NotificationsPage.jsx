import { useMemo, useState } from 'react';
import { Bell, CheckCheck } from 'lucide-react';
import { useNavigate, useOutletContext } from 'react-router-dom';
import { toast } from 'sonner';
import { EmptyState } from '../../components/common/EmptyState';
import { ErrorState } from '../../components/common/ErrorState';
import { LoadingSkeleton } from '../../components/common/LoadingSkeleton';
import { PageHeader } from '../../components/common/PageHeader';
import { useAsyncData } from '../../hooks/useAsyncData';
import { reportService } from '../../services/reportService';
import { cn, formatRelativeTime } from '../../utils/formatters';

export function NotificationsPage() {
  const navigate = useNavigate();
  const outletCtx = useOutletContext();
  const { data: notifications, loading, error, refetch } = useAsyncData(
    () => reportService.getNotifications(),
    []
  );
  const [filter, setFilter] = useState('all');

  const filtered = useMemo(() => {
    const list = notifications || [];
    if (filter === 'unread') return list.filter((n) => !n.read);
    if (filter === 'critical') return list.filter((n) => n.type === 'critical');
    if (filter === 'warning') return list.filter((n) => n.type === 'warning');
    return list;
  }, [notifications, filter]);

  const unreadCount = (notifications || []).filter((n) => !n.read).length;

  const handleMarkRead = async (notif) => {
    if (!notif.read) {
      await reportService.markNotificationRead(notif.id);
      await refetch();
      outletCtx?.refreshShellMetadata?.();
    }
    if (notif.route) {
      navigate(notif.route);
    }
  };

  const handleMarkAll = async () => {
    await reportService.markAllNotificationsRead();
    toast.success('All notifications marked as read');
    await refetch();
    outletCtx?.refreshShellMetadata?.();
  };

  if (loading) {
    return (
      <div className="space-y-6">
        <PageHeader title="Notifications" subtitle="Important maintenance alerts, approvals, and manager updates." />
        <LoadingSkeleton variant="table" count={5} />
      </div>
    );
  }

  if (error) {
    return <ErrorState title="Unable to load notifications" message={error} onRetry={refetch} />;
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Notifications"
        subtitle={`${unreadCount} unread alert${unreadCount === 1 ? '' : 's'} across your owned properties.`}
        actions={
          unreadCount > 0 ? (
            <button
              type="button"
              onClick={handleMarkAll}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#E2E8F0] bg-white px-3.5 py-2 text-xs font-semibold text-[#2563EB] hover:bg-blue-50"
            >
              <CheckCheck className="h-4 w-4" />
              Mark All as Read
            </button>
          ) : null
        }
      />

      <div className="flex flex-wrap gap-2">
        {[
          { key: 'all', label: `All (${(notifications || []).length})` },
          { key: 'unread', label: `Unread (${unreadCount})` },
          { key: 'critical', label: 'Critical Alerts' },
          { key: 'warning', label: 'AI / Warnings' },
        ].map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setFilter(tab.key)}
            className={`rounded-lg border px-3.5 py-1.5 text-xs font-semibold ${
              filter === tab.key
                ? 'border-[#2563EB] bg-[#2563EB] text-white'
                : 'border-[#E2E8F0] bg-white text-[#64748B] hover:text-[#0F172A]'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          icon={Bell}
          title="No notifications in this view"
          description="You are caught up on maintenance alerts and property manager updates."
        />
      ) : (
        <div className="overflow-hidden rounded-xl border border-[#E2E8F0] bg-white divide-y divide-[#E2E8F0] shadow-xs">
          {filtered.map((notif) => (
            <button
              key={notif.id}
              type="button"
              onClick={() => handleMarkRead(notif)}
              className={cn(
                'flex w-full items-start gap-3.5 px-5 py-4 text-left transition-colors hover:bg-slate-50',
                !notif.read && 'bg-blue-50/35'
              )}
            >
              <span
                className={cn(
                  'mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full',
                  notif.type === 'critical'
                    ? 'bg-[#DC2626]'
                    : notif.type === 'warning'
                      ? 'bg-[#F59E0B]'
                      : 'bg-[#2563EB]'
                )}
              />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-semibold text-[#0F172A]">{notif.title}</p>
                  <span className="text-xs text-[#64748B]">{formatRelativeTime(notif.timestamp)}</span>
                </div>
                <p className="mt-1 text-xs leading-relaxed text-[#64748B]">{notif.message}</p>
              </div>
              {!notif.read && (
                <span className="shrink-0 rounded bg-blue-100 px-2 py-0.5 text-[10px] font-semibold text-[#1D4ED8]">
                  New
                </span>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
