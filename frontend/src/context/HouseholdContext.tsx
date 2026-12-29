import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";

import {
  getApiErrorMessage,
  getStoredHouseholdId,
  setStoredHouseholdId,
} from "../lib/api";
import { listHouseholds } from "../services/householdService";
import type { Household } from "../types/api";
import { useAuth } from "./AuthContext";

interface HouseholdContextValue {
  households: Household[];
  activeHousehold: Household | null;
  isLoading: boolean;
  error: string | null;
  setActiveHouseholdId: (id: string) => void;
  refreshHouseholds: (preferredId?: string) => Promise<Household[]>;
}

const HouseholdContext = createContext<HouseholdContextValue | null>(null);

export function HouseholdProvider({ children }: { children: ReactNode }) {
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const [households, setHouseholds] = useState<Household[]>([]);
  const [activeId, setActiveId] = useState<string | null>(() => getStoredHouseholdId());
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selectValidHousehold = useCallback((list: Household[], preferredId?: string | null) => {
    if (list.length === 0) {
      setActiveId(null);
      setStoredHouseholdId(null);
      return;
    }
    const candidate = preferredId && list.some((h) => h.id === preferredId) ? preferredId : list[0].id;
    setActiveId(candidate);
    setStoredHouseholdId(candidate);
  }, []);

  const refreshHouseholds = useCallback(
    async (preferredId?: string): Promise<Household[]> => {
      setIsLoading(true);
      setError(null);
      try {
        const list = await listHouseholds();
        setHouseholds(list);
        selectValidHousehold(list, preferredId ?? getStoredHouseholdId());
        return list;
      } catch (err) {
        setError(getApiErrorMessage(err, "Unable to load households."));
        return [];
      } finally {
        setIsLoading(false);
      }
    },
    [selectValidHousehold],
  );

  useEffect(() => {
    if (authLoading) return;
    if (!isAuthenticated) {
      setHouseholds([]);
      setActiveId(null);
      setError(null);
      return;
    }
    void refreshHouseholds();
  }, [authLoading, isAuthenticated, refreshHouseholds]);

  const setActiveHouseholdId = useCallback((id: string) => {
    setActiveId(id);
    setStoredHouseholdId(id);
  }, []);

  const activeHousehold = useMemo(
    () => households.find((h) => h.id === activeId) ?? null,
    [households, activeId],
  );

  const value = useMemo<HouseholdContextValue>(
    () => ({
      households,
      activeHousehold,
      isLoading,
      error,
      setActiveHouseholdId,
      refreshHouseholds,
    }),
    [households, activeHousehold, isLoading, error, setActiveHouseholdId, refreshHouseholds],
  );

  return <HouseholdContext.Provider value={value}>{children}</HouseholdContext.Provider>;
}

export function useHouseholds(): HouseholdContextValue {
  const ctx = useContext(HouseholdContext);
  if (!ctx) {
    throw new Error("useHouseholds must be used within a HouseholdProvider");
  }
  return ctx;
}
