import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import {
  TOKEN_STORAGE_KEY,
  getStoredToken,
  setStoredHouseholdId,
  setStoredToken,
  setUnauthorizedHandler,
} from "../lib/api";
import { fetchCurrentUser, loginUser, registerUser } from "../services/authService";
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
  const [isLoading, setIsLoading] = useState<boolean>(() => Boolean(getStoredToken()));
  const syncRequestRef = useRef(0);

  const clearSession = useCallback(() => {
    syncRequestRef.current += 1;
    setStoredToken(null);
    setStoredHouseholdId(null);
    setUser(null);
  }, []);

  const logout = useCallback(() => {
    clearSession();
  }, [clearSession]);

  const syncUserFromStorage = useCallback(() => {
    const requestId = ++syncRequestRef.current;
    const token = getStoredToken();
    if (!token) {
      setStoredHouseholdId(null);
      setUser(null);
      setIsLoading(false);
      return;
    }

    setIsLoading(true);
    fetchCurrentUser()
      .then((profile) => {
        if (syncRequestRef.current !== requestId) return;
        setUser((prev) => {
          if (prev && prev.id !== profile.id) {
            setStoredHouseholdId(null);
          }
          return profile;
        });
      })
      .catch(() => {
        if (syncRequestRef.current !== requestId) return;
        setStoredToken(null);
        setStoredHouseholdId(null);
        setUser(null);
      })
      .finally(() => {
        if (syncRequestRef.current !== requestId) return;
        setIsLoading(false);
      });
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      syncRequestRef.current += 1;
      setStoredHouseholdId(null);
      setUser(null);
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    syncUserFromStorage();
  }, [syncUserFromStorage]);

  useEffect(() => {
    const handleStorageChange = (event: StorageEvent) => {
      if (event.key !== null && event.key !== TOKEN_STORAGE_KEY) return;
      if (event.key === TOKEN_STORAGE_KEY && event.newValue === event.oldValue) return;
      // Clear stale user/household immediately so UI cannot submit requests with a different tab's token.
      setStoredHouseholdId(null);
      setUser(null);
      syncUserFromStorage();
    };

    window.addEventListener("storage", handleStorageChange);
    return () => window.removeEventListener("storage", handleStorageChange);
  }, [syncUserFromStorage]);

  const login = useCallback(async (email: string, password: string) => {
    const requestId = ++syncRequestRef.current;
    const tokenResponse = await loginUser({ email, password });
    setStoredHouseholdId(null);
    setStoredToken(tokenResponse.access_token);
    try {
      const profile = await fetchCurrentUser();
      if (syncRequestRef.current === requestId) {
        setUser(profile);
      }
    } catch (error) {
      if (syncRequestRef.current === requestId) {
        setStoredToken(null);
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
