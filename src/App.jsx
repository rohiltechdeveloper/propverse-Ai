import { Suspense, lazy } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Toaster } from 'sonner';
import { LoadingSkeleton } from './components/common/LoadingSkeleton';
import { AppLayout } from './components/layout/AppLayout';
import { AuthProvider } from './context/AuthContext';
import { ProtectedRoute } from './routes/ProtectedRoute';

const LoginPage = lazy(() => import('./pages/auth/LoginPage').then((m) => ({ default: m.LoginPage })));
const RegisterPage = lazy(() =>
  import('./pages/auth/RegisterPage').then((m) => ({ default: m.RegisterPage }))
);
const UnauthorizedPage = lazy(() =>
  import('./pages/auth/UnauthorizedPage').then((m) => ({ default: m.UnauthorizedPage }))
);
const NotFoundPage = lazy(() =>
  import('./pages/auth/NotFoundPage').then((m) => ({ default: m.NotFoundPage }))
);
const DashboardPage = lazy(() =>
  import('./pages/dashboard/DashboardPage').then((m) => ({ default: m.DashboardPage }))
);
const PropertiesPage = lazy(() =>
  import('./pages/properties/PropertiesPage').then((m) => ({ default: m.PropertiesPage }))
);
const AddPropertyPage = lazy(() =>
  import('./pages/properties/AddPropertyPage').then((m) => ({ default: m.AddPropertyPage }))
);
const PropertyDetailPage = lazy(() =>
  import('./pages/properties/PropertyDetailPage').then((m) => ({ default: m.PropertyDetailPage }))
);
const ListingsPage = lazy(() =>
  import('./pages/listings/ListingsPage').then((m) => ({ default: m.ListingsPage }))
);
const EnquiriesOffersPage = lazy(() =>
  import('./pages/enquiries/EnquiriesOffersPage').then((m) => ({ default: m.EnquiriesOffersPage }))
);
const DealsTransactionsPage = lazy(() =>
  import('./pages/deals/DealsTransactionsPage').then((m) => ({ default: m.DealsTransactionsPage }))
);
const BrokersPage = lazy(() =>
  import('./pages/brokers/BrokersPage').then((m) => ({ default: m.BrokersPage }))
);
const RolePlaceholderPage = lazy(() =>
  import('./pages/auth/RolePlaceholderPage').then((m) => ({ default: m.RolePlaceholderPage }))
);
const ComplaintsPage = lazy(() =>
  import('./pages/complaints/ComplaintsPage').then((m) => ({ default: m.ComplaintsPage }))
);
const ComplaintDetailPage = lazy(() =>
  import('./pages/complaints/ComplaintDetailPage').then((m) => ({
    default: m.ComplaintDetailPage,
  }))
);
const AiInsightsPage = lazy(() =>
  import('./pages/insights/AiInsightsPage').then((m) => ({ default: m.AiInsightsPage }))
);
const RepairsPage = lazy(() =>
  import('./pages/repairs/RepairsPage').then((m) => ({ default: m.RepairsPage }))
);
const RepairDetailPage = lazy(() =>
  import('./pages/repairs/RepairDetailPage').then((m) => ({ default: m.RepairDetailPage }))
);
const ApprovalsPage = lazy(() =>
  import('./pages/approvals/ApprovalsPage').then((m) => ({ default: m.ApprovalsPage }))
);
const PropertyPassportPage = lazy(() =>
  import('./pages/passport/PropertyPassportPage').then((m) => ({
    default: m.PropertyPassportPage,
  }))
);
const ReportsPage = lazy(() =>
  import('./pages/reports/ReportsPage').then((m) => ({ default: m.ReportsPage }))
);
const SettingsPage = lazy(() =>
  import('./pages/settings/SettingsPage').then((m) => ({ default: m.SettingsPage }))
);
const ManagersPage = lazy(() =>
  import('./pages/managers/ManagersPage').then((m) => ({ default: m.ManagersPage }))
);
const NotificationsPage = lazy(() =>
  import('./pages/notifications/NotificationsPage').then((m) => ({
    default: m.NotificationsPage,
  }))
);

function RouteFallback() {
  return (
    <div className="p-6">
      <LoadingSkeleton variant="detail" />
    </div>
  );
}

export function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Toaster position="top-right" richColors closeButton />
        <Suspense fallback={<RouteFallback />}>
          <Routes>
            <Route path="/" element={<Navigate to="/owner/dashboard" replace />} />
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />
            <Route path="/unauthorized" element={<UnauthorizedPage />} />

            <Route element={<ProtectedRoute />}>
              <Route path="/owner" element={<AppLayout />}>
                <Route index element={<Navigate to="/owner/dashboard" replace />} />
                <Route path="dashboard" element={<DashboardPage />} />
                <Route path="properties" element={<PropertiesPage />} />
                <Route path="properties/new" element={<AddPropertyPage />} />
                <Route path="properties/:propertyId" element={<PropertyDetailPage />} />
                <Route path="listings" element={<ListingsPage />} />
                <Route path="enquiries" element={<EnquiriesOffersPage />} />
                <Route path="deals" element={<DealsTransactionsPage />} />
                <Route path="brokers" element={<BrokersPage />} />
                <Route path="managers" element={<ManagersPage />} />
                <Route path="complaints" element={<ComplaintsPage />} />
                <Route path="complaints/:complaintId" element={<ComplaintDetailPage />} />
                <Route path="ai-insights" element={<AiInsightsPage />} />
                <Route path="repairs" element={<RepairsPage />} />
                <Route path="repairs/:repairId" element={<RepairDetailPage />} />
                <Route path="approvals" element={<ApprovalsPage />} />
                <Route path="property-passport" element={<PropertyPassportPage />} />
                <Route path="reports" element={<ReportsPage />} />
                <Route path="notifications" element={<NotificationsPage />} />
                <Route path="settings" element={<SettingsPage />} />
              </Route>
            </Route>

            {/* Unified 5-Role Dashboard Routes (No Super Admin) */}
            <Route
              path="/manager/dashboard"
              element={
                <RolePlaceholderPage
                  roleLabel="Property Manager"
                  description="Property Manager operations are ready to merge into this unified app once the Owner Panel Stitch design is approved."
                />
              }
            />
            <Route
              path="/broker/dashboard"
              element={
                <RolePlaceholderPage
                  roleLabel="Broker"
                  description="Broker portal now runs standalone at d:\Propverse AI\broker-portal (port 5175) during local development."
                />
              }
            />
            <Route
              path="/user/dashboard"
              element={
                <RolePlaceholderPage
                  roleLabel="User (Buyer / Tenant)"
                  description="Unified Buyer & Tenant experience connecting marketplace browsing with maintenance complaint tracking."
                />
              }
            />
            <Route
              path="/technician/dashboard"
              element={
                <RolePlaceholderPage
                  roleLabel="Technician"
                  description="Technician job dispatch, progress updates, and repair verification evidence uploads."
                />
              }
            />

            <Route path="*" element={<NotFoundPage />} />
          </Routes>
        </Suspense>
      </BrowserRouter>
    </AuthProvider>
  );
}

export default App;
