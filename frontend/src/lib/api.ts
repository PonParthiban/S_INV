import axios, { AxiosError } from "axios";

export const TOKEN_STORAGE_KEY = "smart_pantry_token";
export const HOUSEHOLD_STORAGE_KEY = "smart_pantry_active_household";

const baseURL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

export const api = axios.create({
  baseURL,
  headers: {
    "Content-Type": "application/json",
  },
});

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function getStoredToken(): string | null {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null): void {
  if (token) {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

export function getStoredHouseholdId(): string | null {
  return localStorage.getItem(HOUSEHOLD_STORAGE_KEY);
}

export function setStoredHouseholdId(householdId: string | null): void {
  if (householdId) {
    localStorage.setItem(HOUSEHOLD_STORAGE_KEY, householdId);
  } else {
    localStorage.removeItem(HOUSEHOLD_STORAGE_KEY);
  }
}

api.interceptors.request.use((config) => {
  const token = getStoredToken();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    const status = error.response?.status;
    const requestUrl = error.config?.url ?? "";
    const isAuthAttempt =
      requestUrl.includes("/auth/login") || requestUrl.includes("/auth/register");

    if (status === 401 && !isAuthAttempt && getStoredToken()) {
      setStoredToken(null);
      unauthorizedHandler?.();
    }
    return Promise.reject(error);
  },
);

interface ValidationDetailItem {
  loc?: (string | number)[];
  msg?: string;
}

export function getApiErrorMessage(error: unknown, fallback = "Something went wrong."): string {
  if (!axios.isAxiosError(error)) {
    return error instanceof Error ? error.message : fallback;
  }

  if (!error.response) {
    return "Unable to reach the server. Please check your connection.";
  }

  const { status, data } = error.response;
  const detail = (data as { detail?: unknown } | undefined)?.detail;

  if (typeof detail === "string" && detail.trim().length > 0) {
    return detail;
  }

  if (Array.isArray(detail) && detail.length > 0) {
    const messages = (detail as ValidationDetailItem[])
      .map((item) => {
        const field = item.loc?.filter((part) => part !== "body").join(".");
        const msg = item.msg?.replace(/^Value error,\s*/i, "");
        if (field && msg) return `${field}: ${msg}`;
        return msg ?? null;
      })
      .filter((msg): msg is string => Boolean(msg));
    if (messages.length > 0) {
      return messages.join(" • ");
    }
  }

  switch (status) {
    case 401:
      return "Your session has expired. Please sign in again.";
    case 403:
      return "You do not have permission to perform this action.";
    case 404:
      return "The requested resource was not found.";
    case 409:
      return "This action conflicts with the current state.";
    case 422:
      return "Please check your input and try again.";
    default:
      return fallback;
  }
}

export function getApiErrorStatus(error: unknown): number | undefined {
  if (axios.isAxiosError(error)) {
    return error.response?.status;
  }
  return undefined;
}
