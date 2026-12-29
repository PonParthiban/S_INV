import type { ExpiryStatus, StockStatus } from "../types/api";

export function formatQuantity(raw: string | number): string {
  const num = typeof raw === "number" ? raw : Number(raw);
  if (!Number.isFinite(num)) return String(raw);
  if (Number.isInteger(num)) return String(num);
  return num.toFixed(3).replace(/\.?0+$/, "");
}

export function formatRelativeTime(isoDate: string): string {
  const date = new Date(isoDate);
  if (Number.isNaN(date.getTime())) return "";
  const diffSeconds = Math.floor((Date.now() - date.getTime()) / 1000);
  if (diffSeconds < 60) return "Just now";
  const diffMinutes = Math.floor(diffSeconds / 60);
  if (diffMinutes < 60) return `${diffMinutes}m ago`;
  const diffHours = Math.floor(diffMinutes / 60);
  if (diffHours < 24) return `${diffHours}h ago`;
  const diffDays = Math.floor(diffHours / 24);
  if (diffDays < 7) return `${diffDays}d ago`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export const STOCK_STATUS_META: Record<
  StockStatus,
  { label: string; badgeClass: string; dotClass: string }
> = {
  IN_STOCK: {
    label: "In stock",
    badgeClass: "bg-emerald-50 text-emerald-700 ring-emerald-200/80",
    dotClass: "bg-emerald-500",
  },
  LOW_STOCK: {
    label: "Low stock",
    badgeClass: "bg-amber-50 text-amber-800 ring-amber-200/90",
    dotClass: "bg-amber-500",
  },
  OUT_OF_STOCK: {
    label: "Out of stock",
    badgeClass: "bg-rose-50 text-rose-700 ring-rose-200/80",
    dotClass: "bg-rose-500",
  },
};

export function formatExpiryDate(isoDate: string | null): string {
  if (!isoDate) return "No expiry";
  const parts = isoDate.split("-");
  if (parts.length !== 3) return isoDate;
  const year = Number(parts[0]);
  const month = Number(parts[1]);
  const day = Number(parts[2]);
  if (!Number.isFinite(year) || !Number.isFinite(month) || !Number.isFinite(day)) return isoDate;
  // Construct as local calendar date so YYYY-MM-DD never shifts backward by UTC offset.
  const date = new Date(year, month - 1, day);
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

export const EXPIRY_STATUS_META: Record<
  ExpiryStatus,
  { label: string; badgeClass: string; dotClass: string }
> = {
  EXPIRED: {
    label: "Expired",
    badgeClass: "bg-rose-50 text-rose-700 ring-rose-200/90",
    dotClass: "bg-rose-600",
  },
  EXPIRING_TODAY: {
    label: "Expires today",
    badgeClass: "bg-orange-50 text-orange-800 ring-orange-200/90",
    dotClass: "bg-orange-500",
  },
  EXPIRING_SOON: {
    label: "Expiring soon",
    badgeClass: "bg-amber-50 text-amber-800 ring-amber-200/90",
    dotClass: "bg-amber-500",
  },
  SAFE: {
    label: "Fresh",
    badgeClass: "bg-emerald-50 text-emerald-700 ring-emerald-200/80",
    dotClass: "bg-emerald-500",
  },
  NO_EXPIRY: {
    label: "No expiry",
    badgeClass: "bg-stone-100 text-stone-600 ring-stone-200/80",
    dotClass: "bg-stone-400",
  },
};

export const CATEGORY_BAR_COLORS: Record<string, string> = {
  Grains: "bg-amber-500",
  Dairy: "bg-sky-500",
  Produce: "bg-emerald-500",
  Spices: "bg-orange-500",
  Oils: "bg-yellow-500",
  Snacks: "bg-rose-400",
  Beverages: "bg-teal-500",
  Other: "bg-stone-400",
};
