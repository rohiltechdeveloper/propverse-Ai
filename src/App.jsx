import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Toaster } from 'sonner';
import { BrokerLayout } from './components/broker/BrokerLayout';
import { AuthProvider, useAuth } from './context/AuthContext';
import { LoginPage } from './pages/auth/LoginPage';
import { RegisterPage } from './pages/auth/RegisterPage';
import { BrokerAutomationPage } from './pages/broker/BrokerAutomationPage';
import { BrokerClientsPage } from './pages/broker/BrokerClientsPage';
import { BrokerDashboardPage } from './pages/broker/BrokerDashboardPage';
import { BrokerDealsPage } from './pages/broker/BrokerDealsPage';
import { BrokerDiscoverPage } from './pages/broker/BrokerDiscoverPage';
import { BrokerEnquiriesPage } from './pages/broker/BrokerEnquiriesPage';
import { BrokerListingsPage } from './pages/broker/BrokerListingsPage';
import { BrokerProfilePage } from './pages/broker/BrokerProfilePage';

function ProtectedBrokerRoute({ children }) {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#FBF9FC] text-xs font-semibold text-[#0F2442]">
        Loading Broker Portal...
      </div>
    );
  }
  if (!user) return <Navigate to="/login" replace />;
  return children;
}

export function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Toaster position="top-right" richColors closeButton />
        <Routes>
          <Route path="/" element={<Navigate to="/broker/dashboard" replace />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="/register" element={<RegisterPage />} />
          <Route
            path="/broker"
            element={
              <ProtectedBrokerRoute>
                <BrokerLayout />
              </ProtectedBrokerRoute>
            }
          >
            <Route index element={<Navigate to="/broker/dashboard" replace />} />
            <Route path="dashboard" element={<BrokerDashboardPage />} />
            <Route path="discover" element={<BrokerDiscoverPage />} />
            <Route path="listings" element={<BrokerListingsPage />} />
            <Route path="clients" element={<BrokerClientsPage />} />
            <Route path="enquiries" element={<BrokerEnquiriesPage />} />
            <Route path="deals" element={<BrokerDealsPage />} />
            <Route path="automation" element={<BrokerAutomationPage />} />
            <Route path="profile" element={<BrokerProfilePage />} />
          </Route>
          <Route path="*" element={<Navigate to="/broker/dashboard" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
}

export default App;
