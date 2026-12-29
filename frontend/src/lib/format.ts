import type { StockStatus } from "../types/api";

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
