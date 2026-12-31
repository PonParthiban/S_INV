import { api } from "../lib/api";
import type { TokenResponse, User } from "../types/api";

export async function registerUser(payload: {
  email: string;
  full_name: string;
  password: string;
}): Promise<User> {
  const { data } = await api.post<User>("/auth/register", payload);
  return data;
}

export async function loginUser(payload: {
  email: string;
  password: string;
}): Promise<TokenResponse> {
  const { data } = await api.post<TokenResponse>("/auth/login", payload);
  return data;
}

export async function logoutUser(csrfToken?: string | null): Promise<void> {
  const headers = csrfToken ? { "X-CSRF-Token": csrfToken } : undefined;
  await api.post("/auth/logout", null, { headers });
}

export async function logoutAllSessions(): Promise<{ revoked_sessions: number }> {
  const { data } = await api.post<{ revoked_sessions: number }>("/auth/logout-all");
  return data;
}

export async function fetchCurrentUser(): Promise<User> {
  const { data } = await api.get<User>("/api/v1/users/me");
  return data;
}
