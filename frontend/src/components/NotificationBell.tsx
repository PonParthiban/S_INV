import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useHouseholds } from "../context/HouseholdContext";
import { useNotifications } from "../context/NotificationContext";
import { useToast } from "../context/ToastContext";
import { getApiErrorMessage } from "../lib/api";
import { formatRelativeTime } from "../lib/format";
import { getNotificationInventoryLink, getNotificationStyle } from "../lib/notifications";
import {
  generateNotifications,
  listNotifications,
  markNotificationRead,
} from "../services/notificationService";
import type { NotificationItem } from "../types/api";
import { BellIcon } from "./Icons";

export function NotificationBell() {
  const { activeHousehold } = useHouseholds();
  const { unreadCount, setUnreadCount, refreshUnreadCount } = useNotifications();
  const toast = useToast();
  const navigate = useNavigate();

  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleEscape);
    };
  }, [open]);

  const loadPreview = async () => {
    if (!activeHousehold) {
      setItems([]);
      return;
    }
    setLoading(true);
    try {
      const data = await listNotifications(activeHousehold.id, { page: 1, page_size: 5 });
      setItems(data.items);
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to load notifications."));
    } finally {
      setLoading(false);
    }
  };

  const handleToggle = () => {
    const next = !open;
    setOpen(next);
    if (next) {
      void loadPreview();
      void refreshUnreadCount();
    }
  };

  const handleGenerate = async () => {
    if (!activeHousehold) return;
    setGenerating(true);
    try {
      const result = await generateNotifications(activeHousehold.id);
      setUnreadCount(result.total_unread);
      toast.success(
        result.created_count > 0
          ? `Found ${result.created_count} new alert${result.created_count === 1 ? "" : "s"}.`
          : "No new alerts found.",
      );
      await loadPreview();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to check alerts."));
    } finally {
      setGenerating(false);
    }
  };

  const handleItemClick = async (notification: NotificationItem) => {
    if (!activeHousehold) return;
    if (!notification.is_read) {
      try {
        await markNotificationRead(activeHousehold.id, notification.id);
        setUnreadCount(Math.max(0, unreadCount - 1));
      } catch {
        // Proceed with navigation even if marking read fails transiently.
      }
    }
    setOpen(false);
    navigate(getNotificationInventoryLink(notification));
  };

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={handleToggle}
        aria-label={`Notifications${unreadCount > 0 ? ` (${unreadCount} unread)` : ""}`}
        aria-expanded={open}
        className="relative inline-flex h-9 w-9 items-center justify-center rounded-xl border border-stone-200 bg-white text-stone-700 transition hover:bg-stone-100 hover:text-stone-900"
      >
        <BellIcon className="h-4.5 w-4.5" />
        {unreadCount > 0 && (
          <span className="absolute -top-1 -right-1 flex h-4.5 min-w-4.5 items-center justify-center rounded-full bg-rose-600 px-1 text-[10px] font-bold text-white shadow-sm">
            {unreadCount > 99 ? "99+" : unreadCount}
          </span>
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Recent notifications"
          className="fixed inset-x-3 top-16 z-40 rounded-2xl border border-stone-200 bg-white shadow-xl sm:absolute sm:inset-x-auto sm:top-full sm:right-0 sm:mt-2 sm:w-80"
        >
          <div className="flex items-center justify-between border-b border-stone-100 px-4 py-3">
            <h2 className="text-sm font-semibold text-stone-900">Notifications</h2>
            <button
              type="button"
              disabled={!activeHousehold || generating}
              onClick={() => void handleGenerate()}
              className="text-xs font-semibold text-emerald-700 hover:text-emerald-800 disabled:opacity-40"
            >
              {generating ? "Checking…" : "Check alerts"}
            </button>
          </div>

          <div className="max-h-80 overflow-y-auto">
            {!activeHousehold ? (
              <p className="px-4 py-6 text-center text-xs text-stone-500">
                Select a household to view notifications.
              </p>
            ) : loading ? (
              <p className="px-4 py-6 text-center text-xs text-stone-500">Loading…</p>
            ) : items.length === 0 ? (
              <p className="px-4 py-6 text-center text-xs text-stone-500">
                You're all caught up. No alerts right now.
              </p>
            ) : (
              <ul className="divide-y divide-stone-100">
                {items.map((item) => {
                  const style = getNotificationStyle(item);
                  return (
                    <li key={item.id}>
                      <button
                        type="button"
                        onClick={() => void handleItemClick(item)}
                        className={`flex w-full items-start gap-2.5 px-4 py-3 text-left transition hover:bg-stone-50 ${
                          item.is_read ? "opacity-70" : "bg-stone-50/40"
                        }`}
                      >
                        <span
                          className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${style.dotClass}`}
                          aria-hidden="true"
                        />
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-xs font-semibold text-stone-900">
                            {item.title}
                          </p>
                          <p className="mt-0.5 line-clamp-2 text-[11px] text-stone-500">
                            {item.message}
                          </p>
                          <p className="mt-1 text-[10px] text-stone-400">
                            {formatRelativeTime(item.created_at)}
                            {!item.is_read ? " · Unread" : ""}
                          </p>
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          <div className="border-t border-stone-100 px-4 py-2.5 text-center">
            <Link
              to="/notifications"
              onClick={() => setOpen(false)}
              className="text-xs font-semibold text-emerald-700 hover:text-emerald-800"
            >
              View all notifications
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}
