import { useEffect, useRef, useState } from 'react';
import { Bell, CheckCheck } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { cn, formatRelativeTime } from '../../utils/formatters';

export function NotificationDropdown({
  notifications = [],
  onMarkRead,
  onMarkAllRead,
}) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef(null);
  const navigate = useNavigate();

  const unreadCount = notifications.filter((n) => !n.read).length;

  useEffect(() => {
    const handleOutside = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setOpen(false);
      }
    };
    const handleEscape = (e) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('keydown', handleEscape);
    return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('keydown', handleEscape);
    };
  }, []);

  const handleNotificationClick = (notif) => {
    if (!notif.read) {
      onMarkRead?.(notif.id);
    }
    setOpen(false);
    if (notif.route) {
      navigate(notif.route);
    }
  };

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-label={`Notifications (${unreadCount} unread)`}
        aria-expanded={open}
        className="relative flex h-9 w-9 items-center justify-center rounded-lg border border-[#E2E8F0] bg-white text-[#64748B] hover:bg-slate-50 hover:text-[#0F172A]"
      >
        <Bell className="h-4 w-4" aria-hidden="true" />
        {unreadCount > 0 && (
          <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-[#DC2626] px-1 text-[10px] font-semibold text-white">
            {unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div
          role="region"
          aria-label="Notifications panel"
          className="absolute right-0 z-40 mt-2 w-80 max-w-[calc(100vw-2rem)] sm:w-96 rounded-xl border border-[#E2E8F0] bg-white shadow-lg"
        >
          <div className="flex items-center justify-between border-b border-[#E2E8F0] px-4 py-3">
            <div>
              <p className="text-sm font-semibold text-[#0F172A]">Notifications</p>
              <p className="text-xs text-[#64748B]">
                {unreadCount > 0 ? `${unreadCount} unread alerts` : 'All caught up'}
              </p>
            </div>
            {unreadCount > 0 && (
              <button
                type="button"
                onClick={onMarkAllRead}
                className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-[#2563EB] hover:bg-blue-50"
              >
                <CheckCheck className="h-3.5 w-3.5" />
                Mark all read
              </button>
            )}
          </div>

          <div className="max-h-80 divide-y divide-[#E2E8F0] overflow-y-auto">
            {notifications.length === 0 ? (
              <p className="px-4 py-8 text-center text-xs text-[#64748B]">
                No notifications available.
              </p>
            ) : (
              notifications.map((notif) => (
                <button
                  key={notif.id}
                  type="button"
                  onClick={() => handleNotificationClick(notif)}
                  className={cn(
                    'flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-slate-50',
                    !notif.read && 'bg-blue-50/40'
                  )}
                >
                  <span
                    className={cn(
                      'mt-1.5 h-2 w-2 shrink-0 rounded-full',
                      notif.type === 'critical'
                        ? 'bg-[#DC2626]'
                        : notif.type === 'warning'
                          ? 'bg-[#F59E0B]'
                          : 'bg-[#2563EB]'
                    )}
                    aria-hidden="true"
                  />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <p className="truncate text-xs font-semibold text-[#0F172A]">
                        {notif.title}
                      </p>
                      <span className="shrink-0 text-[11px] text-[#64748B]">
                        {formatRelativeTime(notif.timestamp)}
                      </span>
                    </div>
                    <p className="mt-0.5 text-xs leading-relaxed text-[#64748B]">
                      {notif.message}
                    </p>
                  </div>
                </button>
              ))
            )}
          </div>

          <div className="border-t border-[#E2E8F0] px-4 py-2.5 text-center">
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                navigate('/owner/notifications');
              }}
              className="text-xs font-semibold text-[#2563EB] hover:text-[#1D4ED8]"
            >
              View all notifications
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
