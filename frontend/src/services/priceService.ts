import { api } from "../lib/api";
import type {
  ItemPriceHistoryResponse,
  PriceQueryParams,
  PriceSummary,
  ReceiptPriceListResponse,
} from "../types/api";

export async function listPriceHistory(
  householdId: string,
  params: PriceQueryParams = {},
  signal?: AbortSignal,
): Promise<ReceiptPriceListResponse> {
  const query: Record<string, string | number> = {};
  if (params.search && params.search.trim()) query.search = params.search.trim();
  if (params.store_name && params.store_name.trim()) query.store_name = params.store_name.trim();
  if (params.start_date) query.start_date = params.start_date;
  if (params.end_date) query.end_date = params.end_date;
  if (params.page) query.page = params.page;
  if (params.page_size) query.page_size = params.page_size;

  const { data } = await api.get<ReceiptPriceListResponse>(
    `/api/v1/households/${householdId}/prices`,
    { params: query, signal },
  );
  return data;
}

export async function getPriceSummary(
  householdId: string,
  params: Pick<PriceQueryParams, "start_date" | "end_date"> = {},
  signal?: AbortSignal,
): Promise<PriceSummary> {
  const query: Record<string, string> = {};
  if (params.start_date) query.start_date = params.start_date;
  if (params.end_date) query.end_date = params.end_date;

  const { data } = await api.get<PriceSummary>(
    `/api/v1/households/${householdId}/prices/summary`,
    { params: query, signal },
  );
  return data;
}

export async function getItemPriceHistory(
  householdId: string,
  itemName: string,
  signal?: AbortSignal,
): Promise<ItemPriceHistoryResponse> {
  const { data } = await api.get<ItemPriceHistoryResponse>(
    `/api/v1/households/${householdId}/prices/items/${encodeURIComponent(itemName)}`,
    { signal },
  );
  return data;
}
