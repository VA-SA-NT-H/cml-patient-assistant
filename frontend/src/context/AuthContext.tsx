import { createContext, useContext, useState, useEffect, useRef, type ReactNode } from 'react';
import { apiClient } from '../api';

interface User {
  user_id: string;
  email: string;
  name: string;
  picture_url: string;
  role?: string;
  intent?: string;
}

export interface Grant {
  patient_id: string;
  name: string | null;
  picture_url: string | null;
  role: 'viewer' | 'editor';
}

interface AuthState {
  user: User | null;
  token: string | null;
  isAuthenticated: boolean;
  authChecked: boolean;
  role: string | null;
  intent: string | null;
  grants: Grant[];
  grantsLoaded: boolean;
  activePatientId: string | null;
  setActivePatientId: (id: string | null) => void;
  refreshGrants: () => Promise<Grant[]>;
  login: (intent?: 'patient' | 'support') => void;
  logout: () => void;
  setToken: (token: string) => void;
}

const AuthContext = createContext<AuthState | undefined>(undefined);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [token, setToken] = useState<string | null>(localStorage.getItem('token'));
  const [grants, setGrants] = useState<Grant[]>([]);
  const [grantsLoaded, setGrantsLoaded] = useState(false);
  const [activePatientId, setActivePatientIdState] = useState<string | null>(null);
  const fetchSeq = useRef(0);

  // Bootstrap session on mount: try cookie auth even when no localStorage
  // token exists (HttpOnly cookie survives browser restarts; legacy token path
  // is still supported during the transition window).
  useEffect(() => {
    if (token) {
      apiClient.setToken(token);
    }
    fetchUser();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  const fetchUser = async () => {
    const seq = ++fetchSeq.current;
    setAuthChecked(false);
    try {
      const response = await apiClient.get('/auth/me');
      if (seq !== fetchSeq.current) return;
      if (response.ok) {
        const userData = await response.json();
        if (seq !== fetchSeq.current) return;
        // Load caregiver grants before setting user so the default-patient
        // effect never runs with grants=[] (stale-patient race).
        await refreshGrants();
        if (seq !== fetchSeq.current) return;
        setUser(userData);
      } else if (response.status === 401) {
        logout();
      } else {
        // Transient server/network failure: keep the session, surface the error
        console.error('Failed to fetch user profile (status', response.status, ')');
      }
    } catch (error) {
      // Transient network failure: do not wipe the session
      console.error('Failed to fetch user profile:', error);
    } finally {
      // Bootstrap settled (success, 401 via apiClient throw, or network
      // failure): ProtectedRoute may now decide from user/isAuthenticated.
      // Cookie-only logins have no localStorage token to gate on.
      if (seq === fetchSeq.current) {
        setAuthChecked(true);
      }
    }
  };

  const refreshGrants = async (): Promise<Grant[]> => {
    try {
      const g = await apiClient.getAccessPatients();
      setGrants(Array.isArray(g) ? g : []);
      return Array.isArray(g) ? g : [];
    } catch {
      setGrants([]);
      return [];
    } finally {
      setGrantsLoaded(true);
    }
  };

  const setActivePatientId = (id: string | null) => {
    setActivePatientIdState(id);
    apiClient.setActivePatient(id);
  };

  // Default the effective patient once user + grants are known:
  // - patient login: always their own data (they must never see another
  //   patient's records, even if the same email holds caregiver grants);
  // - supporter login: the first granted patient (or self while the
  //   waiting screen is up).
  useEffect(() => {
    if (!user || !grantsLoaded || activePatientId !== null) return;
    if (user.intent !== 'support') {
      setActivePatientId(user.user_id);
      return;
    }
    const pick = grants.length >= 1 ? grants[0].patient_id : user.user_id;
    setActivePatientId(pick);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user, grants, grantsLoaded, activePatientId]);

  const login = (intent: 'patient' | 'support' = 'patient') => {
    window.location.href = `${apiClient.getBaseUrl()}/auth/google?intent=${intent}`;
  };

  const logout = () => {
    fetchSeq.current += 1;
    const currentToken = token ?? localStorage.getItem('token');
    // Clear the HttpOnly auth cookie and revoke JWT server-side (best effort)
    // so the 24h credential does not survive sign-out on a shared browser.
    fetch(`${apiClient.getBaseUrl()}/auth/logout`, {
      method: 'POST',
      credentials: 'include',
      headers: currentToken ? { Authorization: `Bearer ${currentToken}` } : undefined,
    }).catch(() => { /* local cleanup still proceeds */ });
    localStorage.removeItem('token');
    apiClient.setToken(null);
    setToken(null);
    setUser(null);
    setGrants([]);
    setGrantsLoaded(false);
    setActivePatientId(null);
  };

  const handleSetToken = (newToken: string) => {
    fetchSeq.current += 1;
    localStorage.setItem('token', newToken);
    apiClient.setToken(newToken);
    setToken(newToken);
  };

  return (
    <AuthContext.Provider value={{
      user,
      token,
      isAuthenticated: !!user,
      authChecked,
      role: user?.role ?? null,
      intent: user?.intent ?? null,
      grants,
      grantsLoaded,
      activePatientId,
      setActivePatientId,
      refreshGrants,
      login,
      logout,
      setToken: handleSetToken
    }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
