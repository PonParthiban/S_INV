export const CATEGORIES = [
  "Grains",
  "Dairy",
  "Produce",
  "Spices",
  "Oils",
  "Snacks",
  "Beverages",
  "Other",
] as const;

export type ItemCategory = (typeof CATEGORIES)[number];

export const UNITS = ["pcs", "packets", "g", "kg", "ml", "L"] as const;

export type ItemUnit = (typeof UNITS)[number];

export type HouseholdRole = "OWNER" | "MEMBER";

export type StockStatus = "IN_STOCK" | "LOW_STOCK" | "OUT_OF_STOCK";

export type InventorySortBy = "name" | "quantity" | "created_at" | "updated_at";

export type SortOrder = "asc" | "desc";

export interface User {
  id: string;
  email: string;
  full_name: string;
  created_at: string;
  updated_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface Household {
  id: string;
  name: string;
  role: HouseholdRole;
  created_at: string;
  updated_at: string;
}

export interface HouseholdMember {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: HouseholdRole;
  created_at: string;
}

export interface InventoryItem {
  id: string;
  household_id: string;
  name: string;
  category: ItemCategory;
  quantity: string;
  unit: ItemUnit;
  minimum_stock: string;
  stock_status: StockStatus;
  created_at: string;
  updated_at: string;
}

export interface InventoryItemPayload {
  name: string;
  category: ItemCategory;
  quantity: string;
  unit: ItemUnit;
  minimum_stock: string;
}

export interface InventoryListResponse {
  items: InventoryItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface InventoryQueryParams {
  search?: string;
  category?: ItemCategory | "";
  low_stock?: boolean | null;
  sort_by?: InventorySortBy;
  sort_order?: SortOrder;
  page?: number;
  page_size?: number;
}

export interface InventorySummary {
  total_items: number;
  in_stock_count: number;
  low_stock_count: number;
  out_of_stock_count: number;
  category_counts: Record<string, number>;
  quantity_by_unit: Record<string, string>;
  recently_updated: InventoryItem[];
}
