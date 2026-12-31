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
  csrf_token?: string | null;
}

export type InvitationStatus = "PENDING" | "ACCEPTED" | "REVOKED" | "EXPIRED";

export interface HouseholdInvitation {
  id: string;
  household_id: string;
  household_name: string | null;
  email: string;
  role: HouseholdRole;
  status: InvitationStatus;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
  created_at: string;
  delivery_status: string;
  dev_invitation_token?: string | null;
}

export interface UserInvitation {
  id: string;
  household_id: string;
  household_name: string;
  email: string;
  role: HouseholdRole;
  status: InvitationStatus;
  expires_at: string;
  created_at: string;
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
  restocked_at?: string | null;
  restocked_inventory_item_id?: string | null;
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

export type ConsumptionSource = "MANUAL" | "SUGGESTION" | "QUICK_ADJUST" | "STOCK_AUDIT";

export interface ConsumptionRecord {
  id: string;
  household_id: string;
  inventory_item_id: string | null;
  recorded_by: string | null;
  item_name: string;
  category: ItemCategory;
  quantity_consumed: string;
  unit: ItemUnit;
  consumed_at: string;
  source?: ConsumptionSource;
  notes: string | null;
  created_at: string;
}

export type AnalyticsPeriod = "daily" | "weekly" | "monthly";

export type PredictionConfidence = "HIGH" | "MEDIUM" | "LOW" | "INSUFFICIENT_DATA";

export type ConsumptionTrend = "INCREASING" | "DECREASING" | "STABLE" | "INSUFFICIENT_DATA";

export type SuggestionStatus = "PENDING" | "CONFIRMED" | "EDITED" | "REJECTED" | "IGNORED";

export type SuggestionAction = "CONFIRM" | "EDIT" | "REJECT" | "IGNORE";

export type SuggestionRejectReason =
  | "TOO_HIGH"
  | "TOO_LOW"
  | "NOT_CONSUMED"
  | "SPOILED_DISCARDED"
  | "TRANSFERRED"
  | "OTHER";

export type StockAuditReason =
  | "CONSUMED"
  | "SPOILED_EXPIRED"
  | "TRANSFERRED"
  | "MEASUREMENT_CORRECTION"
  | "UNKNOWN_OTHER";

export interface ItemIntelligence {
  inventory_item_id: string | null;
  item_name: string;
  category: ItemCategory;
  unit: ItemUnit;
  records_used: number;
  unique_days: number;
  span_days: number;
  total_consumed: string;
  last_consumed_at: string | null;
  avg_interval_days: number | null;
  frequency_per_week: number | null;
  moving_avg_daily: string | null;
  weighted_avg_daily: string | null;
  avg_daily_consumption: string | null;
  avg_weekly_consumption: string | null;
  predicted_daily_quantity: string | null;
  predicted_weekly_quantity: string | null;
  weekday_factor: number | null;
  coefficient_of_variation: number | null;
  trend_direction: ConsumptionTrend;
  trend_change_pct: number | null;
  behavior_shift_detected: boolean;
  confidence: PredictionConfidence;
  confidence_reason: string;
  current_stock: string | null;
  estimated_days_remaining: number | null;
  estimated_depletion_date?: string | null;
  days_since_last_consumption?: number | null;
  inactive_detected?: boolean;
  outliers_excluded_count?: number;
  pattern_label: string;
}

export interface ConsumptionAnalyticsResponse {
  period: AnalyticsPeriod;
  window_days: number;
  as_of_date: string;
  total_records: number;
  tracked_items_count: number;
  behavior_shifts_count: number;
  items: ItemIntelligence[];
}

export interface ConsumptionPredictionsResponse {
  as_of_date: string;
  generated_at?: string | null;
  items: ItemIntelligence[];
}

export interface ConsumptionTrendBucket {
  label: string;
  start_date: string;
  end_date: string;
  actual_quantity: string;
  predicted_quantity: string | null;
}

export interface ConsumptionTrendSeries {
  inventory_item_id: string | null;
  item_name: string;
  unit: ItemUnit;
  confidence: PredictionConfidence;
  inactive_detected: boolean;
  buckets: ConsumptionTrendBucket[];
}

export interface ConsumptionTrendsResponse {
  period: AnalyticsPeriod;
  as_of_date: string;
  series: ConsumptionTrendSeries[];
}

export interface PredictionAccuracySummary {
  evaluated_count: number;
  mean_absolute_error: number | null;
  mean_percentage_error: number | null;
  correction_count: number;
}

export interface PredictionHistoryRecord {
  id: string;
  inventory_item_id: string | null;
  item_name: string;
  category: ItemCategory;
  unit: ItemUnit;
  prediction_date: string;
  window_days: number;
  records_used: number;
  predicted_daily_quantity: string | null;
  predicted_weekly_quantity: string | null;
  moving_avg_daily: string | null;
  weighted_avg_daily: string | null;
  trend_direction: ConsumptionTrend;
  trend_change_pct: number | null;
  behavior_shift_detected: boolean;
  confidence: PredictionConfidence;
  confidence_reason: string;
  estimated_days_remaining: number | null;
  actual_quantity: string | null;
  error_amount: string | null;
  user_corrected: boolean;
  evaluated_at: string | null;
  created_at: string;
}

export interface PredictionHistoryResponse {
  items: PredictionHistoryRecord[];
  accuracy: PredictionAccuracySummary;
}

export interface ConsumptionSuggestion {
  id: string;
  household_id: string;
  inventory_item_id: string | null;
  prediction_id: string | null;
  consumption_record_id: string | null;
  responded_by: string | null;
  item_name: string;
  category: ItemCategory;
  unit: ItemUnit;
  suggested_quantity: string;
  confirmed_quantity: string | null;
  suggestion_date: string;
  status: SuggestionStatus;
  confidence: PredictionConfidence;
  message: string;
  reject_reason?: SuggestionRejectReason | null;
  reject_note?: string | null;
  responded_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface SuggestionRespondPayload {
  action: SuggestionAction;
  quantity_consumed?: string;
  consumed_at?: string;
  notes?: string | null;
  reject_reason?: SuggestionRejectReason | null;
  reject_note?: string | null;
}

export interface StockAuditPayload {
  physical_quantity: string;
  reason: StockAuditReason;
  notes?: string | null;
}

export interface StockAuditRecord {
  id: string;
  household_id: string;
  inventory_item_id: string | null;
  audited_by: string | null;
  consumption_record_id: string | null;
  item_name: string;
  unit: ItemUnit;
  recorded_quantity: string;
  physical_quantity: string;
  difference: string;
  reason: StockAuditReason;
  notes: string | null;
  audited_at: string;
}

export interface StockAuditResponse {
  audit: StockAuditRecord;
  inventory_item: InventoryItem;
  consumption_record: ConsumptionRecord | null;
}

export interface SuggestionRespondResponse {
  suggestion: ConsumptionSuggestion;
  consumption_record: ConsumptionRecord | null;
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

export type NotificationType = "EXPIRY" | "LOW_STOCK" | "OUT_OF_STOCK" | "PREDICTED_DEPLETION";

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

export interface MoveToInventoryPayload {
  action: "increase" | "create";
  inventory_item_id?: string | null;
  name?: string;
  category?: ItemCategory;
  quantity?: string;
  unit?: ItemUnit;
  minimum_stock?: string;
  expiry_date?: string | null;
}

export interface MoveToInventoryResponse {
  action: "increase" | "create";
  shopping_item: ShoppingListItem;
  inventory_item: InventoryItem;
}

export interface ReceiptPrice {
  id: string;
  household_id: string;
  document_import_id: string;
  inventory_item_id: string | null;
  item_name: string;
  store_name: string | null;
  purchase_date: string | null;
  quantity: string | null;
  unit: string | null;
  unit_price: string | null;
  line_total: string | null;
  created_at: string;
}

export interface ReceiptPriceListResponse {
  items: ReceiptPrice[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface StoreSpendSummary {
  store_name: string;
  record_count: number;
  total_spend: string;
}

export interface PriceSummary {
  total_records: number;
  distinct_items: number;
  distinct_stores: number;
  total_spend: string;
  top_stores: StoreSpendSummary[];
  latest_purchases: ReceiptPrice[];
}

export interface ItemPriceStats {
  record_count: number;
  min_unit_price: string | null;
  max_unit_price: string | null;
  avg_unit_price: string | null;
  latest_unit_price: string | null;
  latest_purchase_date: string | null;
  latest_store_name: string | null;
}

export interface ItemPriceHistoryResponse {
  item_name: string;
  stats: ItemPriceStats;
  entries: ReceiptPrice[];
}

export interface PriceQueryParams {
  search?: string;
  store_name?: string;
  start_date?: string;
  end_date?: string;
  page?: number;
  page_size?: number;
}
