import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Toaster } from 'sonner';
import { BrokerLayout } from './components/broker/BrokerLayout';
import { BrokerClientsPage } from './pages/broker/BrokerClientsPage';
import { BrokerDashboardPage } from './pages/broker/BrokerDashboardPage';
import { BrokerDealsPage } from './pages/broker/BrokerDealsPage';
import { BrokerDiscoverPage } from './pages/broker/BrokerDiscoverPage';
import { BrokerEnquiriesPage } from './pages/broker/BrokerEnquiriesPage';
import { BrokerListingsPage } from './pages/broker/BrokerListingsPage';

export function App() {
  return (
    <BrowserRouter>
      <Toaster position="top-right" richColors closeButton />
      <Routes>
        <Route path="/" element={<Navigate to="/broker/dashboard" replace />} />
        <Route path="/login" element={<Navigate to="/broker/dashboard" replace />} />
        <Route path="/broker" element={<BrokerLayout />}>
          <Route index element={<Navigate to="/broker/dashboard" replace />} />
          <Route path="dashboard" element={<BrokerDashboardPage />} />
          <Route path="discover" element={<BrokerDiscoverPage />} />
          <Route path="listings" element={<BrokerListingsPage />} />
          <Route path="clients" element={<BrokerClientsPage />} />
          <Route path="enquiries" element={<BrokerEnquiriesPage />} />
          <Route path="deals" element={<BrokerDealsPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/broker/dashboard" replace />} />
      </Routes>
    </BrowserRouter>
  );
}

export default App;
