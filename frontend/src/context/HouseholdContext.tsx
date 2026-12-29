import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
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
  const { user, isLoading: authLoading } = useAuth();
  const userId = user?.id ?? null;
  const [households, setHouseholds] = useState<Household[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestSeqRef = useRef(0);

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
      const requestId = ++requestSeqRef.current;
      setIsLoading(true);
      setError(null);
      try {
        const list = await listHouseholds();
        if (requestSeqRef.current !== requestId) return [];
        setHouseholds(list);
        selectValidHousehold(list, preferredId ?? getStoredHouseholdId());
        return list;
      } catch (err) {
        if (requestSeqRef.current !== requestId) return [];
        setError(getApiErrorMessage(err, "Unable to load households."));
        return [];
      } finally {
        if (requestSeqRef.current === requestId) {
          setIsLoading(false);
        }
      }
    },
    [selectValidHousehold],
  );

  useEffect(() => {
    if (authLoading) return;
    requestSeqRef.current += 1;
    setHouseholds([]);
    setActiveId(null);
    setError(null);
    if (!userId) {
      setStoredHouseholdId(null);
      setIsLoading(false);
      return;
    }
    void refreshHouseholds();
  }, [authLoading, userId, refreshHouseholds]);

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
