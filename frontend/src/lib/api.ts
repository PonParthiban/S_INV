import axios, { AxiosError, type InternalAxiosRequestConfig } from "axios";

import type { TokenResponse } from "../types/api";

// Legacy key cleaned up on startup; access and refresh tokens are never persisted in localStorage.
export const LEGACY_TOKEN_STORAGE_KEY = "smart_pantry_token";
export const AUTH_EVENT_STORAGE_KEY = "smart_pantry_auth_event";
export const HOUSEHOLD_STORAGE_KEY = "smart_pantry_active_household";
const CSRF_COOKIE_NAME = "sp_csrf_token";
const CSRF_HEADER_NAME = "X-CSRF-Token";

const baseURL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

export const api = axios.create({
  baseURL,
  withCredentials: true,
  headers: {
    "Content-Type": "application/json",
  },
});

let inMemoryAccessToken: string | null = null;
let inMemoryCsrfToken: string | null = null;
let unauthorizedHandler: (() => void) | null = null;
let refreshInFlight: Promise<string | null> | null = null;

interface RetryableRequestConfig extends InternalAxiosRequestConfig {
  _retry?: boolean;
}

function readCookie(name: string): string | null {
  const prefix = `${name}=`;
  const parts = document.cookie.split(";");
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

export function clearLegacyStoredToken(): void {
  try {
    localStorage.removeItem(LEGACY_TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage errors in restricted browser modes.
  }
}

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

export function getAccessToken(): string | null {
  return inMemoryAccessToken;
}

export function setAccessToken(token: string | null): void {
  inMemoryAccessToken = token;
}

export function getCsrfToken(): string | null {
  return inMemoryCsrfToken ?? readCookie(CSRF_COOKIE_NAME);
}

export function setCsrfToken(token: string | null): void {
  inMemoryCsrfToken = token;
}

export function clearSessionTokens(): void {
  inMemoryAccessToken = null;
  inMemoryCsrfToken = null;
}

// Backwards-compatible exports for any callers importing old names.
export const getStoredToken = getAccessToken;
export const setStoredToken = setAccessToken;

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

export function broadcastAuthEvent(type: "login" | "logout"): void {
  try {
    localStorage.setItem(AUTH_EVENT_STORAGE_KEY, `${type}:${Date.now()}`);
  } catch {
    // Ignore storage errors.
  }
}

/**
 * Request a fresh short-lived access token using the HttpOnly refresh cookie.
 * Concurrent callers share a single in-flight request to avoid rotation races.
 */
export async function refreshAccessToken(): Promise<string | null> {
  if (refreshInFlight) {
    return refreshInFlight;
  }

  refreshInFlight = (async () => {
    try {
      const csrf = getCsrfToken();
      const headers: Record<string, string> = {};
      if (csrf) {
        headers[CSRF_HEADER_NAME] = csrf;
      }
      const { data } = await axios.post<TokenResponse>(
        `${baseURL}/auth/refresh`,
        null,
        {
          withCredentials: true,
          headers,
        },
      );
      setAccessToken(data.access_token);
      if (data.csrf_token) {
        setCsrfToken(data.csrf_token);
      }
      return data.access_token;
    } catch {
      clearSessionTokens();
      return null;
    } finally {
      refreshInFlight = null;
    }
  })();

  return refreshInFlight;
}

api.interceptors.request.use((config) => {
  const token = getAccessToken();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  const csrf = getCsrfToken();
  if (csrf && !config.headers[CSRF_HEADER_NAME]) {
    config.headers[CSRF_HEADER_NAME] = csrf;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const status = error.response?.status;
    const config = error.config as RetryableRequestConfig | undefined;
    const requestUrl = config?.url ?? "";

    const isAuthLifecycleEndpoint =
      requestUrl.includes("/auth/login") ||
      requestUrl.includes("/auth/register") ||
      requestUrl.includes("/auth/refresh") ||
      requestUrl.includes("/auth/logout");

    if (status === 401 && config && !config._retry && !isAuthLifecycleEndpoint && getAccessToken()) {
      config._retry = true;
      const newToken = await refreshAccessToken();
      if (newToken) {
        config.headers.Authorization = `Bearer ${newToken}`;
        return api(config);
      }
      clearSessionTokens();
      unauthorizedHandler?.();
    } else if (status === 401 && !isAuthLifecycleEndpoint && getAccessToken()) {
      clearSessionTokens();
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
    case 429:
      return "Too many requests. Please try again in a moment.";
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
