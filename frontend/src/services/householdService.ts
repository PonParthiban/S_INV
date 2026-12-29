import { api } from "../lib/api";
import type { Household, HouseholdMember, HouseholdRole } from "../types/api";

export async function listHouseholds(): Promise<Household[]> {
  const { data } = await api.get<Household[]>("/api/v1/households");
  return data;
}

export async function createHousehold(name: string): Promise<Household> {
  const { data } = await api.post<Household>("/api/v1/households", { name });
  return data;
}

export async function updateHousehold(householdId: string, name: string): Promise<Household> {
  const { data } = await api.patch<Household>(`/api/v1/households/${householdId}`, { name });
  return data;
}

export async function deleteHousehold(householdId: string): Promise<void> {
  await api.delete(`/api/v1/households/${householdId}`);
}

export async function listHouseholdMembers(householdId: string): Promise<HouseholdMember[]> {
  const { data } = await api.get<HouseholdMember[]>(`/api/v1/households/${householdId}/members`);
  return data;
}

export async function addHouseholdMember(
  householdId: string,
  email: string,
): Promise<HouseholdMember> {
  const { data } = await api.post<HouseholdMember>(`/api/v1/households/${householdId}/members`, {
    email,
  });
  return data;
}

export async function removeHouseholdMember(householdId: string, userId: string): Promise<void> {
  await api.delete(`/api/v1/households/${householdId}/members/${userId}`);
}

export async function updateMemberRole(
  householdId: string,
  userId: string,
  role: HouseholdRole,
): Promise<HouseholdMember> {
  const { data } = await api.patch<HouseholdMember>(
    `/api/v1/households/${householdId}/members/${userId}/role`,
    { role },
  );
  return data;
}

export async function transferOwnership(
  householdId: string,
  userId: string,
): Promise<HouseholdMember> {
  const { data } = await api.post<HouseholdMember>(
    `/api/v1/households/${householdId}/transfer-ownership`,
    { user_id: userId },
  );
  return data;
}
