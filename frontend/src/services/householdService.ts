import { api } from "../lib/api";
import type {
  Household,
  HouseholdInvitation,
  HouseholdMember,
  HouseholdRole,
  UserInvitation,
} from "../types/api";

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

export async function createHouseholdInvitation(
  householdId: string,
  email: string,
): Promise<HouseholdInvitation> {
  const { data } = await api.post<HouseholdInvitation>(
    `/api/v1/households/${householdId}/invitations`,
    { email },
  );
  return data;
}

export async function listHouseholdInvitations(
  householdId: string,
): Promise<HouseholdInvitation[]> {
  const { data } = await api.get<HouseholdInvitation[]>(
    `/api/v1/households/${householdId}/invitations`,
  );
  return data;
}

export async function listMyInvitations(): Promise<UserInvitation[]> {
  const { data } = await api.get<UserInvitation[]>("/api/v1/households/invitations");
  return data;
}

export async function acceptInvitationByToken(token: string): Promise<Household> {
  const { data } = await api.post<Household>(
    `/api/v1/households/invitations/${encodeURIComponent(token.trim())}/accept`,
  );
  return data;
}

export async function acceptInvitationById(invitationId: string): Promise<Household> {
  const { data } = await api.post<Household>(
    `/api/v1/households/invitations/id/${invitationId}/accept`,
  );
  return data;
}

export async function revokeHouseholdInvitation(
  invitationId: string,
): Promise<HouseholdInvitation> {
  const { data } = await api.post<HouseholdInvitation>(
    `/api/v1/households/invitations/${invitationId}/revoke`,
  );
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
