import type { NotificationItem } from "../types/api";

export interface NotificationStyle {
  label: string;
  badgeClass: string;
  dotClass: string;
  borderClass: string;
}

export function getNotificationStyle(notification: NotificationItem): NotificationStyle {
  if (notification.type === "OUT_OF_STOCK") {
    return {
      label: "Out of stock",
      badgeClass: "bg-rose-50 text-rose-700 ring-rose-200/90",
      dotClass: "bg-rose-600",
      borderClass: "border-l-rose-500",
    };
  }
  if (notification.type === "LOW_STOCK") {
    return {
      label: "Low stock",
      badgeClass: "bg-yellow-50 text-yellow-800 ring-yellow-300/90",
      dotClass: "bg-yellow-500",
      borderClass: "border-l-yellow-500",
    };
  }
  if (notification.type === "PREDICTED_DEPLETION") {
    return {
      label: "Running out soon",
      badgeClass: "bg-sky-50 text-sky-800 ring-sky-200/90",
      dotClass: "bg-sky-600",
      borderClass: "border-l-sky-500",
    };
  }
  const isExpired = notification.title.toLowerCase().includes("expired");
  if (isExpired) {
    return {
      label: "Expired",
      badgeClass: "bg-rose-50 text-rose-700 ring-rose-200/90",
      dotClass: "bg-rose-600",
      borderClass: "border-l-rose-500",
    };
  }
  return {
    label: "Expiring soon",
    badgeClass: "bg-orange-50 text-orange-800 ring-orange-200/90",
    dotClass: "bg-orange-500",
    borderClass: "border-l-orange-500",
  };
}

export function getNotificationInventoryLink(notification: NotificationItem): string {
  if (notification.type === "PREDICTED_DEPLETION") {
    return "/consumption?tab=intelligence";
  }
  if (notification.type === "OUT_OF_STOCK" || notification.type === "LOW_STOCK") {
    return "/inventory?low_stock=true";
  }
  const isExpired = notification.title.toLowerCase().includes("expired");
  if (isExpired) return "/inventory?expiry_status=EXPIRED";
  const isToday = notification.title.toLowerCase().includes("expires today");
  if (isToday) return "/inventory?expiry_status=EXPIRING_TODAY";
  return "/inventory?expiry_status=EXPIRING_SOON";
}
