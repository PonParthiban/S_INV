import { api } from "../lib/api";
import type {
  AnalyticsPeriod,
  ConsumptionAnalyticsResponse,
  ConsumptionCreatePayload,
  ConsumptionListResponse,
  ConsumptionPredictionsResponse,
  ConsumptionQueryParams,
  ConsumptionRecord,
  ConsumptionSuggestion,
  ConsumptionSummary,
  ConsumptionTrendsResponse,
  PredictionHistoryResponse,
  SuggestionRespondPayload,
  SuggestionRespondResponse,
  SuggestionStatus,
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

export async function getConsumptionAnalytics(
  householdId: string,
  period: AnalyticsPeriod = "weekly",
  signal?: AbortSignal,
): Promise<ConsumptionAnalyticsResponse> {
  const { data } = await api.get<ConsumptionAnalyticsResponse>(
    `/api/v1/households/${householdId}/consumption/analytics`,
    { params: { period }, signal },
  );
  return data;
}

export async function getConsumptionTrends(
  householdId: string,
  period: AnalyticsPeriod = "weekly",
  signal?: AbortSignal,
): Promise<ConsumptionTrendsResponse> {
  const { data } = await api.get<ConsumptionTrendsResponse>(
    `/api/v1/households/${householdId}/consumption/trends`,
    { params: { period }, signal },
  );
  return data;
}

export async function getConsumptionPredictions(
  householdId: string,
  signal?: AbortSignal,
): Promise<ConsumptionPredictionsResponse> {
  const { data } = await api.get<ConsumptionPredictionsResponse>(
    `/api/v1/households/${householdId}/consumption/predictions`,
    { signal },
  );
  return data;
}

export async function refreshConsumptionPredictions(
  householdId: string,
): Promise<ConsumptionPredictionsResponse> {
  const { data } = await api.post<ConsumptionPredictionsResponse>(
    `/api/v1/households/${householdId}/consumption/predictions/refresh`,
  );
  return data;
}

export async function getPredictionHistory(
  householdId: string,
  inventoryItemId?: string,
  signal?: AbortSignal,
): Promise<PredictionHistoryResponse> {
  const params = inventoryItemId ? { inventory_item_id: inventoryItemId } : {};
  const { data } = await api.get<PredictionHistoryResponse>(
    `/api/v1/households/${householdId}/consumption/predictions/history`,
    { params, signal },
  );
  return data;
}

export async function listConsumptionSuggestions(
  householdId: string,
  status?: SuggestionStatus,
  signal?: AbortSignal,
): Promise<ConsumptionSuggestion[]> {
  const params = status ? { status } : {};
  const { data } = await api.get<ConsumptionSuggestion[]>(
    `/api/v1/households/${householdId}/consumption/suggestions`,
    { params, signal },
  );
  return data;
}

export async function generateConsumptionSuggestions(
  householdId: string,
): Promise<ConsumptionSuggestion[]> {
  const { data } = await api.post<ConsumptionSuggestion[]>(
    `/api/v1/households/${householdId}/consumption/suggestions/generate`,
  );
  return data;
}

export async function respondToConsumptionSuggestion(
  householdId: string,
  suggestionId: string,
  payload: SuggestionRespondPayload,
): Promise<SuggestionRespondResponse> {
  const { data } = await api.post<SuggestionRespondResponse>(
    `/api/v1/households/${householdId}/consumption/suggestions/${suggestionId}/respond`,
    payload,
  );
  return data;
}
