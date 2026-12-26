import { useCallback, useEffect, useState } from 'react';
import { registerUnauthorizedHandler } from '../services/apiClient';
import { authService, isOwnerAuthorizedRole } from '../services/authService';
import { AuthContext } from './useAuth';

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  const refreshSession = useCallback(async () => {
    setLoading(true);
    try {
      const currentUser = await authService.getCurrentUser();
      setUser(currentUser);
    } catch {
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    authService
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

  const logout = useCallback(async () => {
    await authService.logout();
    setUser(null);
  }, []);

  useEffect(() => {
    registerUnauthorizedHandler(() => {
      setUser(null);
    });
  }, []);

  const login = useCallback(async (credentials) => {
    const result = await authService.login(credentials);
    setUser(result.user);
    return result.user;
  }, []);

  const updateUserState = useCallback((nextUser) => {
    setUser(nextUser);
  }, []);

  const isAuthenticated = Boolean(user);
  const isAuthorizedOwner = Boolean(user && isOwnerAuthorizedRole(user.role));

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        isAuthenticated,
        isAuthorizedOwner,
        login,
        logout,
        refreshSession,
        updateUserState,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}
