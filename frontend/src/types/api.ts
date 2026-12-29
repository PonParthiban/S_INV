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

export type ExpiryStatus = "EXPIRED" | "EXPIRING_TODAY" | "EXPIRING_SOON" | "SAFE" | "NO_EXPIRY";

export const EXPIRY_STATUSES: readonly ExpiryStatus[] = [
  "EXPIRED",
  "EXPIRING_TODAY",
  "EXPIRING_SOON",
  "SAFE",
  "NO_EXPIRY",
] as const;

export type InventorySortBy = "name" | "quantity" | "created_at" | "updated_at" | "expiry_date";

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
  expiry_date: string | null;
  expiry_status: ExpiryStatus;
  created_at: string;
  updated_at: string;
}

export interface InventoryItemPayload {
  name: string;
  category: ItemCategory;
  quantity: string;
  unit: ItemUnit;
  minimum_stock: string;
  expiry_date?: string | null;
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
  expiry_status?: ExpiryStatus | "";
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

export interface ExpirySummary {
  as_of_date: string;
  timezone: string;
  total_with_expiry: number;
  expired_count: number;
  expiring_today_count: number;
  expiring_within_3_days_count: number;
  expiring_within_7_days_count: number;
  expiring_within_30_days_count: number;
  no_expiry_count: number;
  upcoming_items: InventoryItem[];
}

export type ShoppingListSortBy = "created_at" | "name";

export interface ShoppingListItem {
  id: string;
  household_id: string;
  name: string;
  category: ItemCategory;
  quantity: string;
  unit: ItemUnit;
  is_purchased: boolean;
  purchased_at: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface ShoppingListItemPayload {
  name: string;
  category: ItemCategory;
  quantity: string;
  unit: ItemUnit;
  notes?: string | null;
  is_purchased?: boolean;
}

export interface ShoppingListResponse {
  items: ShoppingListItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ShoppingListQueryParams {
  search?: string;
  category?: ItemCategory | "";
  is_purchased?: boolean | null;
  sort_by?: ShoppingListSortBy;
  sort_order?: SortOrder;
  page?: number;
  page_size?: number;
}

export interface ShoppingListSummary {
  total_items: number;
  pending_count: number;
  purchased_count: number;
  category_counts: Record<string, number>;
}

export type ConsumptionSortBy = "consumed_at" | "item_name" | "quantity_consumed" | "created_at";

export interface ConsumptionRecord {
  id: string;
  household_id: string;
  inventory_item_id: string | null;
  item_name: string;
  category: ItemCategory;
  quantity_consumed: string;
  unit: ItemUnit;
  consumed_at: string;
  notes: string | null;
  created_at: string;
}

export interface ConsumptionCreatePayload {
  inventory_item_id: string;
  quantity_consumed: string;
  consumed_at?: string;
  notes?: string | null;
}

export interface ConsumptionListResponse {
  items: ConsumptionRecord[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ConsumptionQueryParams {
  search?: string;
  category?: ItemCategory | "";
  start_date?: string;
  end_date?: string;
  sort_by?: ConsumptionSortBy;
  sort_order?: SortOrder;
  page?: number;
  page_size?: number;
}

export interface TopConsumedItem {
  item_name: string;
  unit: ItemUnit;
  total_quantity: string;
  record_count: number;
}

export interface ConsumptionSummary {
  total_records: number;
  quantity_by_unit: Record<string, string>;
  category_counts: Record<string, number>;
  top_items: TopConsumedItem[];
}

export type NotificationType = "EXPIRY" | "LOW_STOCK" | "OUT_OF_STOCK";

export interface NotificationItem {
  id: string;
  household_id: string;
  type: NotificationType;
  title: string;
  message: string;
  inventory_item_id: string | null;
  is_read: boolean;
  read_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface NotificationListResponse {
  items: NotificationItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface NotificationSummary {
  total_count: number;
  unread_count: number;
  counts_by_type: Record<string, number>;
}

export interface NotificationGenerateResult {
  created_count: number;
  skipped_existing_count: number;
  resolved_count: number;
  total_unread: number;
}

export interface NotificationQueryParams {
  type?: NotificationType | "";
  is_read?: boolean | null;
  sort_order?: SortOrder;
  page?: number;
  page_size?: number;
}

export type DocumentType = "RECEIPT" | "HANDWRITTEN_LIST" | "UNKNOWN";

export type DocumentProcessingStatus = "PENDING" | "PROCESSING" | "COMPLETED" | "FAILED";

export type ReceiptConfirmAction = "increase" | "create" | "skip";

export type ImportDestination = "INVENTORY" | "SHOPPING_LIST";

export interface ExtractedItem {
  name: string;
  category: ItemCategory | null;
  quantity: string | null;
  unit: ItemUnit | null;
  unit_price: string | null;
  line_total: string | null;
  notes: string | null;
  confidence: number | null;
  needs_review: boolean;
  review_reasons: string[];
}

export interface ExtractedDocumentData {
  document_type: DocumentType;
  store_name: string | null;
  purchase_date: string | null;
  total_amount: string | null;
  items: ExtractedItem[];
  overall_confidence: number | null;
  warnings: string[];
}

export interface DocumentImport {
  id: string;
  household_id: string;
  uploaded_by: string | null;
  original_filename: string;
  content_type: string;
  file_size_bytes: number;
  page_count: number;
  document_type: DocumentType;
  processing_status: DocumentProcessingStatus;
  extracted_text: string | null;
  extracted_data: ExtractedDocumentData | null;
  ocr_engine: string | null;
  ocr_confidence: number | null;
  error_message: string | null;
  is_applied: boolean;
  applied_at: string | null;
  applied_summary: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface DocumentImportListResponse {
  items: DocumentImport[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface ConfirmReceiptItemPayload {
  action: ReceiptConfirmAction;
  existing_inventory_item_id: string | null;
  name: string;
  category: ItemCategory;
  quantity: string;
  unit: ItemUnit;
  minimum_stock: string;
  unit_price: string | null;
  line_total: string | null;
}

export interface ConfirmShoppingItemPayload {
  name: string;
  category: ItemCategory;
  quantity: string;
  unit: ItemUnit;
  notes: string | null;
}

export interface DocumentConfirmPayload {
  destination: ImportDestination;
  store_name?: string | null;
  purchase_date?: string | null;
  receipt_items?: ConfirmReceiptItemPayload[];
  shopping_items?: ConfirmShoppingItemPayload[];
}

export interface DocumentConfirmResponse {
  document: DocumentImport;
  summary: Record<string, unknown>;
}
