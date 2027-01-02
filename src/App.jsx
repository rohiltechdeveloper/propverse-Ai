import { Suspense, lazy } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Toaster } from 'sonner';
import { LoadingSkeleton } from './components/common/LoadingSkeleton';
import { ManagerLayout } from './components/manager/layout/ManagerLayout';
import { AuthProvider } from './context/AuthContext';
import { ProtectedRoute } from './routes/ProtectedRoute';

const LoginPage = lazy(() => import('./pages/auth/LoginPage').then((m) => ({ default: m.LoginPage })));
const RegisterPage = lazy(() => import('./pages/auth/RegisterPage').then((m) => ({ default: m.RegisterPage })));
const UnauthorizedPage = lazy(() => import('./pages/auth/UnauthorizedPage').then((m) => ({ default: m.UnauthorizedPage })));
const NotFoundPage = lazy(() => import('./pages/auth/NotFoundPage').then((m) => ({ default: m.NotFoundPage })));

const Dashboard = lazy(() => import('./pages/manager/Dashboard').then((m) => ({ default: m.Dashboard })));
const Properties = lazy(() => import('./pages/manager/Properties').then((m) => ({ default: m.Properties })));
const PropertyDetails = lazy(() => import('./pages/manager/PropertyDetails').then((m) => ({ default: m.PropertyDetails })));
const Units = lazy(() => import('./pages/manager/Units').then((m) => ({ default: m.Units })));
const Tenants = lazy(() => import('./pages/manager/Tenants').then((m) => ({ default: m.Tenants })));
const RentalHandovers = lazy(() => import('./pages/manager/RentalHandovers').then((m) => ({ default: m.RentalHandovers })));
const Complaints = lazy(() => import('./pages/manager/Complaints').then((m) => ({ default: m.Complaints })));
const ComplaintDetails = lazy(() => import('./pages/manager/ComplaintDetails').then((m) => ({ default: m.ComplaintDetails })));
const AIAssessment = lazy(() => import('./pages/manager/AIAssessment').then((m) => ({ default: m.AIAssessment })));
const Technicians = lazy(() => import('./pages/manager/Technicians').then((m) => ({ default: m.Technicians })));
const Repairs = lazy(() => import('./pages/manager/Repairs').then((m) => ({ default: m.Repairs })));
const RepairDetails = lazy(() => import('./pages/manager/RepairDetails').then((m) => ({ default: m.RepairDetails })));
const Approvals = lazy(() => import('./pages/manager/Approvals').then((m) => ({ default: m.Approvals })));
const PropertyPassport = lazy(() => import('./pages/manager/PropertyPassport').then((m) => ({ default: m.PropertyPassport })));
const AIInsights = lazy(() => import('./pages/manager/AIInsights').then((m) => ({ default: m.AIInsights })));
const Reports = lazy(() => import('./pages/manager/Reports').then((m) => ({ default: m.Reports })));
const Notifications = lazy(() => import('./pages/manager/Notifications').then((m) => ({ default: m.Notifications })));
const Settings = lazy(() => import('./pages/manager/Settings').then((m) => ({ default: m.Settings })));
const Profile = lazy(() => import('./pages/manager/Profile').then((m) => ({ default: m.Profile })));

function Fallback() {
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
        <Suspense fallback={<Fallback />}>
          <Routes>
            <Route path="/" element={<Navigate to="/manager/dashboard" replace />} />
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />
            <Route path="/unauthorized" element={<UnauthorizedPage />} />

            <Route element={<ProtectedRoute />}>
              <Route path="/manager" element={<ManagerLayout />}>
                <Route index element={<Navigate to="/manager/dashboard" replace />} />
                <Route path="dashboard" element={<Dashboard />} />
                <Route path="properties" element={<Properties />} />
                <Route path="properties/:propertyId" element={<PropertyDetails />} />
                <Route path="units" element={<Units />} />
                <Route path="tenants" element={<Tenants />} />
                <Route path="handovers" element={<RentalHandovers />} />
                <Route path="complaints" element={<Complaints />} />
                <Route path="complaints/:complaintId" element={<ComplaintDetails />} />
                <Route path="ai-assessment" element={<AIAssessment />} />
                <Route path="technicians" element={<Technicians />} />
                <Route path="repairs" element={<Repairs />} />
                <Route path="repairs/:repairId" element={<RepairDetails />} />
                <Route path="approvals" element={<Approvals />} />
                <Route path="property-passport" element={<PropertyPassport />} />
                <Route path="ai-insights" element={<AIInsights />} />
                <Route path="reports" element={<Reports />} />
                <Route path="notifications" element={<Notifications />} />
                <Route path="settings" element={<Settings />} />
                <Route path="profile" element={<Profile />} />
              </Route>
            </Route>

            <Route path="*" element={<NotFoundPage />} />
          </Routes>
        </Suspense>
      </BrowserRouter>
    </AuthProvider>
  );
}

export default App;
