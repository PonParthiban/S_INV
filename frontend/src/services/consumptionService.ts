import { api } from "../lib/api";
import type {
  ConsumptionCreatePayload,
  ConsumptionListResponse,
  ConsumptionQueryParams,
  ConsumptionRecord,
  ConsumptionSummary,
} from "../types/api";

export async function listConsumption(
  householdId: string,
  params: ConsumptionQueryParams = {},
  signal?: AbortSignal,
): Promise<ConsumptionListResponse> {
  const query: Record<string, string | number> = {};
  if (params.search && params.search.trim()) query.search = params.search.trim();
  if (params.category) query.category = params.category;
  if (params.start_date) query.start_date = params.start_date;
  if (params.end_date) query.end_date = params.end_date;
  if (params.sort_by) query.sort_by = params.sort_by;
  if (params.sort_order) query.sort_order = params.sort_order;
  if (params.page) query.page = params.page;
  if (params.page_size) query.page_size = params.page_size;

  const { data } = await api.get<ConsumptionListResponse>(
    `/api/v1/households/${householdId}/consumption`,
    { params: query, signal },
  );
  return data;
}

export async function getConsumptionSummary(
  householdId: string,
  params: Pick<ConsumptionQueryParams, "category" | "start_date" | "end_date"> = {},
  signal?: AbortSignal,
): Promise<ConsumptionSummary> {
  const query: Record<string, string> = {};
  if (params.category) query.category = params.category;
  if (params.start_date) query.start_date = params.start_date;
  if (params.end_date) query.end_date = params.end_date;

  const { data } = await api.get<ConsumptionSummary>(
    `/api/v1/households/${householdId}/consumption/summary`,
    { params: query, signal },
  );
  return data;
}

export async function recordConsumption(
  householdId: string,
  payload: ConsumptionCreatePayload,
): Promise<ConsumptionRecord> {
  const { data } = await api.post<ConsumptionRecord>(
    `/api/v1/households/${householdId}/consumption`,
    payload,
  );
  return data;
}

export async function deleteConsumptionRecord(
  householdId: string,
  recordId: string,
): Promise<void> {
  await api.delete(`/api/v1/households/${householdId}/consumption/${recordId}`);
}
