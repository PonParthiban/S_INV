import { api } from "../lib/api";
import type {
  NotificationGenerateResult,
  NotificationItem,
  NotificationListResponse,
  NotificationQueryParams,
  NotificationSummary,
} from "../types/api";

export async function listNotifications(
  householdId: string,
  params: NotificationQueryParams = {},
  signal?: AbortSignal,
): Promise<NotificationListResponse> {
  const query: Record<string, string | number | boolean> = {};
  if (params.type) query.type = params.type;
  if (params.is_read === true || params.is_read === false) query.is_read = params.is_read;
  if (params.sort_order) query.sort_order = params.sort_order;
  if (params.page) query.page = params.page;
  if (params.page_size) query.page_size = params.page_size;

  const { data } = await api.get<NotificationListResponse>(
    `/api/v1/households/${householdId}/notifications`,
    { params: query, signal },
  );
  return data;
}

export async function getNotificationSummary(
  householdId: string,
  signal?: AbortSignal,
): Promise<NotificationSummary> {
  const { data } = await api.get<NotificationSummary>(
    `/api/v1/households/${householdId}/notifications/summary`,
    { signal },
  );
  return data;
}

export async function markNotificationRead(
  householdId: string,
  notificationId: string,
): Promise<NotificationItem> {
  const { data } = await api.patch<NotificationItem>(
    `/api/v1/households/${householdId}/notifications/${notificationId}/read`,
  );
  return data;
}

export async function markAllNotificationsRead(
  householdId: string,
): Promise<{ updated_count: number }> {
  const { data } = await api.patch<{ updated_count: number }>(
    `/api/v1/households/${householdId}/notifications/read-all`,
  );
  return data;
}

export async function deleteNotification(
  householdId: string,
  notificationId: string,
): Promise<void> {
  await api.delete(`/api/v1/households/${householdId}/notifications/${notificationId}`);
}

export async function generateNotifications(
  householdId: string,
): Promise<NotificationGenerateResult> {
  const { data } = await api.post<NotificationGenerateResult>(
    `/api/v1/households/${householdId}/notifications/generate`,
  );
  return data;
}
