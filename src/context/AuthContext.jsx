import { useCallback, useEffect, useState } from 'react';
import { registerUnauthorizedHandler } from '../services/apiClient';
import { isManagerAuthorizedRole, managerService } from '../services/managerService';
import { AuthContext } from './useAuth';

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    managerService
      .getCurrentUser()
      .then((currentUser) => {
        if (active) setUser(currentUser);
      })
      .catch(() => {
        if (active) setUser(null);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    registerUnauthorizedHandler(() => setUser(null));
  }, []);

  const login = useCallback(async (credentials) => {
    const result = await managerService.login(credentials);
    setUser(result.user);
    return result.user;
  }, []);

  const logout = useCallback(async () => {
    await managerService.logout();
    setUser(null);
  }, []);

  const updateUserState = useCallback((nextUser) => {
    setUser(nextUser);
  }, []);

  const isAuthenticated = Boolean(user);
  const isAuthorizedManager = Boolean(user && isManagerAuthorizedRole(user.role));

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        isAuthenticated,
        isAuthorizedManager,
        login,
        logout,
        updateUserState,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}
