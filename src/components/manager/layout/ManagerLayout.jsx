import { useCallback, useEffect, useState } from 'react';
import { Outlet, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { useAuth } from '../../../context/useAuth';
import { managerComplaintService } from '../../../services/managerComplaintService';
import { managerPropertyService } from '../../../services/managerPropertyService';
import { managerRepairService } from '../../../services/managerRepairService';
import { managerService } from '../../../services/managerService';
import { ManagerMobileBottomNav } from './ManagerMobileBottomNav';
import { ManagerSidebar } from './ManagerSidebar';
import { ManagerTopbar } from './ManagerTopbar';

export function ManagerLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [notifications, setNotifications] = useState([]);
  const [badges, setBadges] = useState({});
  const [searchIndex, setSearchIndex] = useState([]);

  const loadShellData = useCallback(async () => {
    const [notifRes, propsRes, complaintsRes, repairsRes, tenantsRes] =
      await Promise.allSettled([
        managerService.getNotifications(),
        managerPropertyService.getAssignedProperties(),
        managerComplaintService.getComplaints(),
        managerRepairService.getRepairs(),
        managerPropertyService.getTenants(),
      ]);

    const notifList = notifRes.status === 'fulfilled' ? notifRes.value || [] : [];
    setNotifications(notifList);

    const openComplaintsCount =
      complaintsRes.status === 'fulfilled'
        ? (complaintsRes.value || []).filter((c) => !['completed', 'verified'].includes(c.status)).length
        : 0;

    setBadges({
      complaints: openComplaintsCount,
      notifications: notifList.filter((n) => !n.read).length,
    });

    const idx = [];
    if (propsRes.status === 'fulfilled') {
      (propsRes.value || []).forEach((p) => {
        idx.push({ id: `p-${p.id}`, title: p.name, subtitle: `${p.district} · Owner: ${p.ownerName}`, category: 'Property', route: `/manager/properties/${p.id}` });
      });
    }
    if (complaintsRes.status === 'fulfilled') {
      (complaintsRes.value || []).forEach((c) => {
        idx.push({ id: `c-${c.id}`, title: `${c.id} — ${c.title}`, subtitle: `${c.propertyName} · Unit ${c.unitNumber}`, category: 'Complaint', route: `/manager/complaints/${c.id}` });
      });
    }
    if (repairsRes.status === 'fulfilled') {
      (repairsRes.value || []).forEach((r) => {
        idx.push({ id: `r-${r.id}`, title: `${r.id} — ${r.description}`, subtitle: `${r.propertyName} · ${r.technicianName || 'Unassigned'}`, category: 'Repair', route: `/manager/repairs/${r.id}` });
      });
    }
    if (tenantsRes.status === 'fulfilled') {
      (tenantsRes.value || []).forEach((t) => {
        idx.push({ id: `t-${t.id}`, title: t.name, subtitle: `${t.propertyName} · Unit ${t.unitNumber}`, category: 'Tenant', route: '/manager/tenants' });
      });
    }
    setSearchIndex(idx);
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      loadShellData();
    }, 0);
    return () => clearTimeout(timer);
  }, [loadShellData]);

  const handleLogout = async () => {
    await logout();
    toast.success('Signed out of Property Manager Portal');
    navigate('/login', { replace: true });
  };

  const handleMarkRead = async (id) => {
    const updated = await managerService.markNotificationRead(id);
    setNotifications(updated);
    setBadges((b) => ({ ...b, notifications: updated.filter((n) => !n.read).length }));
  };

  const handleMarkAllRead = async () => {
    const updated = await managerService.markAllNotificationsRead();
    setNotifications(updated);
    setBadges((b) => ({ ...b, notifications: 0 }));
    toast.success('All notifications marked as read');
  };

  return (
    <div className="flex min-h-screen bg-[#FBF9FC] text-[#0F172A]">
      <ManagerSidebar
        collapsed={collapsed}
        onToggleCollapse={() => setCollapsed((c) => !c)}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
        badges={badges}
        user={user}
        onLogout={handleLogout}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <ManagerTopbar
          onOpenMobileMenu={() => setMobileOpen(true)}
          user={user}
          onLogout={handleLogout}
          notifications={notifications}
          onMarkRead={handleMarkRead}
          onMarkAllRead={handleMarkAllRead}
          searchIndex={searchIndex}
        />

        <main className="flex-1 px-4 py-5 pb-24 sm:px-6 lg:pb-8">
          <div className="mx-auto max-w-7xl">
            <Outlet context={{ refreshShellData: loadShellData }} />
          </div>
        </main>
      </div>

      <ManagerMobileBottomNav
        onOpenMore={() => setMobileOpen(true)}
        openComplaintsCount={badges.complaints || 0}
      />
    </div>
  );
}
