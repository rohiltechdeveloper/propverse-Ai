import { useCallback, useEffect, useState } from 'react';
import { Outlet, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { useAuth } from '../../context/useAuth';
import { approvalService } from '../../services/approvalService';
import { complaintService } from '../../services/complaintService';
import { propertyService } from '../../services/propertyService';
import { repairService } from '../../services/repairService';
import { reportService } from '../../services/reportService';
import { MobileBottomNav } from './MobileBottomNav';
import { Sidebar } from './Sidebar';
import { Topbar } from './Topbar';

export function AppLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [notifications, setNotifications] = useState([]);
  const [pendingApprovalsCount, setPendingApprovalsCount] = useState(0);
  const [searchIndex, setSearchIndex] = useState([]);

  const loadShellMetadata = useCallback(async () => {
    try {
      const [notifRes, approvalsRes, propsRes, complaintsRes, repairsRes] =
        await Promise.allSettled([
          reportService.getNotifications(),
          approvalService.getApprovals(),
          propertyService.getProperties(),
          complaintService.getComplaints(),
          repairService.getRepairs(),
        ]);

      if (notifRes.status === 'fulfilled' && Array.isArray(notifRes.value)) {
        setNotifications(notifRes.value);
      }

      if (approvalsRes.status === 'fulfilled' && Array.isArray(approvalsRes.value)) {
        setPendingApprovalsCount(
          approvalsRes.value.filter((a) => a.status === 'pending').length
        );
      }

      const items = [];
      if (propsRes.status === 'fulfilled' && Array.isArray(propsRes.value)) {
        propsRes.value.forEach((p) => {
          items.push({
            id: `prop-${p.id}`,
            title: p.name,
            subtitle: `${p.district} · ${p.propertyType}`,
            category: 'Property',
            route: `/owner/properties/${p.id}`,
          });
        });
      }
      if (complaintsRes.status === 'fulfilled' && Array.isArray(complaintsRes.value)) {
        complaintsRes.value.forEach((c) => {
          items.push({
            id: `cmp-${c.id}`,
            title: `${c.id} — ${c.title}`,
            subtitle: `${c.propertyName} · Unit ${c.unitNumber}`,
            category: 'Complaint',
            route: `/owner/complaints/${c.id}`,
          });
        });
      }
      if (repairsRes.status === 'fulfilled' && Array.isArray(repairsRes.value?.repairs)) {
        repairsRes.value.repairs.forEach((r) => {
          items.push({
            id: `rep-${r.id}`,
            title: `${r.id} — ${r.title}`,
            subtitle: `${r.propertyName} · ${r.technicianName || 'Unassigned'}`,
            category: 'Repair',
            route: `/owner/repairs/${r.id}`,
          });
        });
      }
      setSearchIndex(items);
    } catch {
      // Shell metadata failures shouldn't block page rendering
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      loadShellMetadata();
    }, 0);
    return () => clearTimeout(timer);
  }, [loadShellMetadata]);

  const handleLogout = async () => {
    await logout();
    toast.success('Signed out of PROPVERSE AI Owner Portal');
    navigate('/login', { replace: true });
  };

  const handleMarkNotificationRead = async (id) => {
    try {
      const updated = await reportService.markNotificationRead(id);
      if (Array.isArray(updated)) setNotifications(updated);
    } catch {
      setNotifications((prev) =>
        prev.map((item) => (item.id === id ? { ...item, read: true } : item))
      );
    }
  };

  const handleMarkAllNotificationsRead = async () => {
    try {
      const updated = await reportService.markAllNotificationsRead();
      if (Array.isArray(updated)) setNotifications(updated);
      toast.success('All notifications marked as read');
    } catch {
      setNotifications((prev) => prev.map((item) => ({ ...item, read: true })));
    }
  };

  return (
    <div className="flex min-h-screen bg-[#FBF9FC] text-[#0F172A]">
      <Sidebar
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        pendingApprovalsCount={pendingApprovalsCount}
        user={user}
        onLogout={handleLogout}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar
          onOpenMobileMenu={() => setMobileMenuOpen(true)}
          user={user}
          onLogout={handleLogout}
          notifications={notifications}
          onMarkNotificationRead={handleMarkNotificationRead}
          onMarkAllNotificationsRead={handleMarkAllNotificationsRead}
          searchIndex={searchIndex}
        />

        <main className="flex-1 px-4 py-5 pb-24 sm:px-6 lg:pb-8">
          <div className="mx-auto max-w-7xl">
            <Outlet context={{ refreshShellMetadata: loadShellMetadata }} />
          </div>
        </main>
      </div>

      <MobileBottomNav onOpenMore={() => setMobileMenuOpen(true)} />
    </div>
  );
}
