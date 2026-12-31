import { api } from "../lib/api";
import type {
  ExpirySummary,
  InventoryItem,
  InventoryItemPayload,
  InventoryListResponse,
  InventoryQueryParams,
  InventorySummary,
  StockAuditPayload,
  StockAuditRecord,
  StockAuditResponse,
} from "../types/api";

export async function listInventory(
  householdId: string,
  params: InventoryQueryParams = {},
  signal?: AbortSignal,
): Promise<InventoryListResponse> {
  const query: Record<string, string | number | boolean> = {};
  if (params.search && params.search.trim()) query.search = params.search.trim();
  if (params.category) query.category = params.category;
  if (params.low_stock === true || params.low_stock === false) query.low_stock = params.low_stock;
  if (params.expiry_status) query.expiry_status = params.expiry_status;
  if (params.sort_by) query.sort_by = params.sort_by;
  if (params.sort_order) query.sort_order = params.sort_order;
  if (params.page) query.page = params.page;
  if (params.page_size) query.page_size = params.page_size;

  const { data } = await api.get<InventoryListResponse>(
    `/api/v1/households/${householdId}/inventory`,
    { params: query, signal },
  );
  return data;
}

export async function getInventorySummary(
  householdId: string,
  signal?: AbortSignal,
): Promise<InventorySummary> {
  const { data } = await api.get<InventorySummary>(
    `/api/v1/households/${householdId}/inventory/summary`,
    { signal },
  );
  return data;
}

export async function getExpirySummary(
  householdId: string,
  signal?: AbortSignal,
): Promise<ExpirySummary> {
  const { data } = await api.get<ExpirySummary>(
    `/api/v1/households/${householdId}/inventory/expiry-summary`,
    { signal },
  );
  return data;
}

export async function createInventoryItem(
  householdId: string,
  payload: InventoryItemPayload,
): Promise<InventoryItem> {
  const { data } = await api.post<InventoryItem>(
    `/api/v1/households/${householdId}/inventory`,
    payload,
  );
  return data;
}

export async function updateInventoryItem(
  householdId: string,
  itemId: string,
  payload: Partial<InventoryItemPayload>,
): Promise<InventoryItem> {
  const { data } = await api.patch<InventoryItem>(
    `/api/v1/households/${householdId}/inventory/${itemId}`,
    payload,
  );
  return data;
}

export async function adjustInventoryQuantity(
  householdId: string,
  itemId: string,
  delta: string,
  recordAsConsumption = false,
  notes?: string,
): Promise<InventoryItem> {
  const { data } = await api.patch<InventoryItem>(
    `/api/v1/households/${householdId}/inventory/${itemId}/quantity`,
    {
      delta,
      record_as_consumption: recordAsConsumption,
      notes: notes || undefined,
    },
  );
  return data;
}

export async function auditInventoryItem(
  householdId: string,
  itemId: string,
  payload: StockAuditPayload,
): Promise<StockAuditResponse> {
  const { data } = await api.post<StockAuditResponse>(
    `/api/v1/households/${householdId}/inventory/${itemId}/audit`,
    payload,
  );
  return data;
}

export async function listStockAudits(
  householdId: string,
  inventoryItemId?: string,
  signal?: AbortSignal,
): Promise<StockAuditRecord[]> {
  const params = inventoryItemId ? { inventory_item_id: inventoryItemId } : {};
  const { data } = await api.get<StockAuditRecord[]>(
    `/api/v1/households/${householdId}/inventory/audits`,
    { params, signal },
  );
  return data;
}

export async function deleteInventoryItem(householdId: string, itemId: string): Promise<void> {
  await api.delete(`/api/v1/households/${householdId}/inventory/${itemId}`);
}
