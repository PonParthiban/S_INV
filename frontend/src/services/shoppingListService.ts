import { api } from "../lib/api";
import type {
  MoveToInventoryPayload,
  MoveToInventoryResponse,
  ShoppingListItem,
  ShoppingListItemPayload,
  ShoppingListQueryParams,
  ShoppingListResponse,
  ShoppingListSummary,
} from "../types/api";

export async function listShoppingList(
  householdId: string,
  params: ShoppingListQueryParams = {},
  signal?: AbortSignal,
): Promise<ShoppingListResponse> {
  const query: Record<string, string | number | boolean> = {};
  if (params.search && params.search.trim()) query.search = params.search.trim();
  if (params.category) query.category = params.category;
  if (params.is_purchased === true || params.is_purchased === false) {
    query.is_purchased = params.is_purchased;
  }
  if (params.sort_by) query.sort_by = params.sort_by;
  if (params.sort_order) query.sort_order = params.sort_order;
  if (params.page) query.page = params.page;
  if (params.page_size) query.page_size = params.page_size;

  const { data } = await api.get<ShoppingListResponse>(
    `/api/v1/households/${householdId}/shopping-list`,
    { params: query, signal },
  );
  return data;
}

export async function getShoppingListSummary(
  householdId: string,
  signal?: AbortSignal,
): Promise<ShoppingListSummary> {
  const { data } = await api.get<ShoppingListSummary>(
    `/api/v1/households/${householdId}/shopping-list/summary`,
    { signal },
  );
  return data;
}

export async function createShoppingListItem(
  householdId: string,
  payload: ShoppingListItemPayload,
): Promise<ShoppingListItem> {
  const { data } = await api.post<ShoppingListItem>(
    `/api/v1/households/${householdId}/shopping-list`,
    payload,
  );
  return data;
}

export async function updateShoppingListItem(
  householdId: string,
  itemId: string,
  payload: Partial<ShoppingListItemPayload>,
): Promise<ShoppingListItem> {
  const { data } = await api.patch<ShoppingListItem>(
    `/api/v1/households/${householdId}/shopping-list/${itemId}`,
    payload,
  );
  return data;
}

export async function deleteShoppingListItem(householdId: string, itemId: string): Promise<void> {
  await api.delete(`/api/v1/households/${householdId}/shopping-list/${itemId}`);
}

export async function moveShoppingItemToInventory(
  householdId: string,
  itemId: string,
  payload: MoveToInventoryPayload,
): Promise<MoveToInventoryResponse> {
  const { data } = await api.post<MoveToInventoryResponse>(
    `/api/v1/households/${householdId}/shopping-list/${itemId}/move-to-inventory`,
    payload,
  );
  return data;
}
