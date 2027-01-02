import { createContext, useContext, useEffect, useState } from 'react';
import { getAuthToken } from '../services/apiClient.js';
import { brokerService } from '../services/brokerService.js';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(() => Boolean(getAuthToken()));

  useEffect(() => {
    const token = getAuthToken();
    if (!token) return;
    brokerService
      .getMe()
      .then((me) => setUser(me))
      .catch(() => {
        brokerService.logout();
        setUser(null);
      })
      .finally(() => setLoading(false));
  }, []);

  const login = async (creds) => {
    const data = await brokerService.login(creds);
    setUser(data.user || (await brokerService.getMe()));
    return data;
  };

  const register = async (payload) => {
    const data = await brokerService.registerBroker(payload);
    setUser(data.user || (await brokerService.getMe()));
    return data;
  };

  const logout = () => {
    brokerService.logout();
    setUser(null);
  };

  return (
    <AuthContext.Provider value={{ user, loading, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  return useContext(AuthContext);
}
