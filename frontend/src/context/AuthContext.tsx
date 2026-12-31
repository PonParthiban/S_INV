import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import {
  AUTH_EVENT_STORAGE_KEY,
  broadcastAuthEvent,
  clearLegacyStoredToken,
  clearSessionTokens,
  getCsrfToken,
  refreshAccessToken,
  setAccessToken,
  setCsrfToken,
  setStoredHouseholdId,
  setUnauthorizedHandler,
} from "../lib/api";
import { fetchCurrentUser, loginUser, logoutUser, registerUser } from "../services/authService";
import type { User } from "../types/api";

interface AuthContextValue {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (payload: { email: string; full_name: string; password: string }) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const syncRequestRef = useRef(0);

  const clearSessionState = useCallback(() => {
    syncRequestRef.current += 1;
    clearSessionTokens();
    setStoredHouseholdId(null);
    setUser(null);
  }, []);

  const logout = useCallback(() => {
    // Capture CSRF token before clearing in-memory session state so the async request includes it.
    const csrfToken = getCsrfToken();
    void logoutUser(csrfToken).catch(() => {
      // Ignore network/401 errors during logout; always clear client state.
    });
    clearSessionState();
    broadcastAuthEvent("logout");
  }, [clearSessionState]);

  const restoreSession = useCallback(async () => {
    const requestId = ++syncRequestRef.current;
    clearLegacyStoredToken();

    // Only attempt silent refresh if a CSRF cookie is present on the app origin,
    // or if we want to probe the HttpOnly refresh cookie once across reloads.
    if (!getCsrfToken()) {
      setUser(null);
      setIsLoading(false);
      return;
    }

    setIsLoading(true);
    try {
      const token = await refreshAccessToken();
      if (syncRequestRef.current !== requestId) return;
      if (!token) {
        clearSessionTokens();
        setStoredHouseholdId(null);
        setUser(null);
        return;
      }
      const profile = await fetchCurrentUser();
      if (syncRequestRef.current !== requestId) return;
      setUser((prev) => {
        if (prev && prev.id !== profile.id) {
          setStoredHouseholdId(null);
        }
        return profile;
      });
    } catch {
      if (syncRequestRef.current !== requestId) return;
      clearSessionTokens();
      setStoredHouseholdId(null);
      setUser(null);
    } finally {
      if (syncRequestRef.current === requestId) {
        setIsLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      syncRequestRef.current += 1;
      clearSessionTokens();
      setStoredHouseholdId(null);
      setUser(null);
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    void restoreSession();
  }, [restoreSession]);

  useEffect(() => {
    const handleStorageChange = (event: StorageEvent) => {
      if (event.key !== AUTH_EVENT_STORAGE_KEY || !event.newValue) return;
      if (event.newValue.startsWith("logout:")) {
        clearSessionState();
      } else if (event.newValue.startsWith("login:")) {
        void restoreSession();
      }
    };

    window.addEventListener("storage", handleStorageChange);
    return () => window.removeEventListener("storage", handleStorageChange);
  }, [clearSessionState, restoreSession]);

  const login = useCallback(async (email: string, password: string) => {
    const requestId = ++syncRequestRef.current;
    const tokenResponse = await loginUser({ email, password });
    setStoredHouseholdId(null);
    setAccessToken(tokenResponse.access_token);
    if (tokenResponse.csrf_token) {
      setCsrfToken(tokenResponse.csrf_token);
    }
    try {
      const profile = await fetchCurrentUser();
      if (syncRequestRef.current === requestId) {
        setUser(profile);
        broadcastAuthEvent("login");
      }
    } catch (error) {
      if (syncRequestRef.current === requestId) {
        clearSessionTokens();
        setStoredHouseholdId(null);
        setUser(null);
      }
      throw error;
    }
  }, []);

  const register = useCallback(
    async (payload: { email: string; full_name: string; password: string }) => {
      await registerUser(payload);
      await login(payload.email, payload.password);
    },
    [login],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isAuthenticated: Boolean(user),
      isLoading,
      login,
      register,
      logout,
    }),
    [user, isLoading, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
