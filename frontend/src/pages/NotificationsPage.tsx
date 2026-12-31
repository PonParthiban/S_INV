import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import { EmptyState, ErrorBanner, LoadingSpinner } from "../components/EmptyState";
import { BellIcon, HouseholdsIcon, TrashIcon } from "../components/Icons";
import { useHouseholds } from "../context/HouseholdContext";
import { useNotifications } from "../context/NotificationContext";
import { useToast } from "../context/ToastContext";
import { getApiErrorMessage } from "../lib/api";
import { formatRelativeTime } from "../lib/format";
import { getNotificationInventoryLink, getNotificationStyle } from "../lib/notifications";
import {
  deleteNotification,
  generateNotifications,
  getNotificationSummary,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from "../services/notificationService";
import type {
  NotificationItem,
  NotificationListResponse,
  NotificationSummary,
  NotificationType,
  SortOrder,
} from "../types/api";

type ReadFilter = "all" | "unread" | "read";

export function NotificationsPage() {
  const { activeHousehold, isLoading: householdLoading } = useHouseholds();
  const { setUnreadCount } = useNotifications();
  const toast = useToast();
  const navigate = useNavigate();

  const [typeFilter, setTypeFilter] = useState<NotificationType | "">("");
  const [readFilter, setReadFilter] = useState<ReadFilter>("all");
  const [sortOrder, setSortOrder] = useState<SortOrder>("desc");
  const [page, setPage] = useState(1);
  const pageSize = 20;

  const [data, setData] = useState<NotificationListResponse | null>(null);
  const [summary, setSummary] = useState<NotificationSummary | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [isGenerating, setIsGenerating] = useState(false);
  const [isMarkingAll, setIsMarkingAll] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setPage(1);
  }, [activeHousehold?.id]);

  const loadNotifications = useCallback(
    async (signal?: AbortSignal) => {
      if (!activeHousehold) {
        setData(null);
        setSummary(null);
        return;
      }
      setIsLoading(true);
      setError(null);
      try {
        const [listData, summaryData] = await Promise.all([
          listNotifications(
            activeHousehold.id,
            {
              type: typeFilter,
              is_read: readFilter === "all" ? null : readFilter === "read",
              sort_order: sortOrder,
              page,
              page_size: pageSize,
            },
            signal,
          ),
          getNotificationSummary(activeHousehold.id, signal),
        ]);
        setData(listData);
        setSummary(summaryData);
        setUnreadCount(summaryData.unread_count);
      } catch (err) {
        if (signal?.aborted) return;
        setError(getApiErrorMessage(err, "Unable to load notifications."));
      } finally {
        if (!signal?.aborted) setIsLoading(false);
      }
    },
    [activeHousehold, typeFilter, readFilter, sortOrder, page, setUnreadCount],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadNotifications(controller.signal);
    return () => controller.abort();
  }, [loadNotifications]);

  const handleGenerate = async () => {
    if (!activeHousehold) return;
    setIsGenerating(true);
    try {
      const result = await generateNotifications(activeHousehold.id);
      toast.success(
        result.created_count > 0
          ? `Generated ${result.created_count} new alert${result.created_count === 1 ? "" : "s"}.`
          : "All alerts are already up to date.",
      );
      setPage(1);
      await loadNotifications();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to generate alerts."));
    } finally {
      setIsGenerating(false);
    }
  };

  const handleMarkAllRead = async () => {
    if (!activeHousehold) return;
    setIsMarkingAll(true);
    try {
      const result = await markAllNotificationsRead(activeHousehold.id);
      toast.success(`Marked ${result.updated_count} notification(s) as read.`);
      await loadNotifications();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to mark notifications as read."));
    } finally {
      setIsMarkingAll(false);
    }
  };

  const handleMarkRead = async (notification: NotificationItem) => {
    if (!activeHousehold || notification.is_read) return;
    try {
      await markNotificationRead(activeHousehold.id, notification.id);
      await loadNotifications();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to mark notification as read."));
    }
  };

  const handleDelete = async (notification: NotificationItem) => {
    if (!activeHousehold) return;
    try {
      await deleteNotification(activeHousehold.id, notification.id);
      toast.success("Notification deleted.");
      if (data && data.items.length === 1 && page > 1) {
        setPage(page - 1);
      } else {
        await loadNotifications();
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to delete notification."));
    }
  };

  const handleNavigate = async (notification: NotificationItem) => {
    if (!activeHousehold) return;
    if (!notification.is_read) {
      try {
        await markNotificationRead(activeHousehold.id, notification.id);
        setUnreadCount(Math.max(0, (summary?.unread_count ?? 1) - 1));
      } catch {
        // Navigate regardless of transient read update failure.
      }
    }
    navigate(getNotificationInventoryLink(notification));
  };

  if (householdLoading) {
    return <LoadingSpinner label="Loading households…" />;
  }

  if (!activeHousehold) {
    return (
      <div className="space-y-6">
        <header>
          <h1 className="text-2xl font-bold tracking-tight text-stone-900">Notifications</h1>
        </header>
        <EmptyState
          icon={<HouseholdsIcon className="h-6 w-6" />}
          title="No household selected"
          description="Create or join a household first to view expiry and stock alerts."
          action={
            <Link
              to="/households"
              className="inline-flex h-11 items-center gap-2 rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white hover:bg-emerald-800"
            >
              Go to Households
            </Link>
          }
        />
      </div>
    );
  }

  const items = data?.items ?? [];
  const hasFilters = Boolean(typeFilter || readFilter !== "all");

  return (
    <div className="space-y-5">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="text-xs font-semibold tracking-wider text-emerald-700 uppercase">
            {activeHousehold.name}
          </p>
          <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-stone-900">Notifications</h1>
          <p className="mt-0.5 text-xs text-stone-500">
            In-app alerts for expiring, expired, low-stock, and out-of-stock pantry items.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={isGenerating}
            onClick={() => void handleGenerate()}
            className="inline-flex h-10 items-center justify-center rounded-xl bg-emerald-700 px-4 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-800 disabled:opacity-50"
          >
            {isGenerating ? "Checking…" : "Check alerts"}
          </button>
          <button
            type="button"
            disabled={isMarkingAll || (summary?.unread_count ?? 0) === 0}
            onClick={() => void handleMarkAllRead()}
            className="inline-flex h-10 items-center justify-center rounded-xl border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-40"
          >
            {isMarkingAll ? "Updating…" : "Mark all read"}
          </button>
        </div>
      </header>

      {summary && (
        <section aria-label="Notification summary" className="grid grid-cols-2 gap-3 lg:grid-cols-5">
          <div className="rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm">
            <p className="text-xs font-medium text-stone-500">Total</p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-stone-900">
              {summary.total_count}
            </p>
          </div>
          <div className="rounded-2xl border border-emerald-200/70 bg-emerald-50/40 p-4 shadow-sm">
            <p className="text-xs font-medium text-emerald-800">Unread</p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-emerald-700">
              {summary.unread_count}
            </p>
          </div>
          <div className="rounded-2xl border border-orange-200/80 bg-orange-50/50 p-4 shadow-sm">
            <p className="text-xs font-medium text-orange-800">Expiry</p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-orange-700">
              {summary.counts_by_type.EXPIRY ?? 0}
            </p>
          </div>
          <div className="rounded-2xl border border-yellow-200/90 bg-yellow-50/50 p-4 shadow-sm">
            <p className="text-xs font-medium text-yellow-800">Low stock</p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-yellow-700">
              {summary.counts_by_type.LOW_STOCK ?? 0}
            </p>
          </div>
          <div className="col-span-2 rounded-2xl border border-rose-200/80 bg-rose-50/50 p-4 shadow-sm lg:col-span-1">
            <p className="text-xs font-medium text-rose-800">Out of stock</p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-rose-700">
              {summary.counts_by_type.OUT_OF_STOCK ?? 0}
            </p>
          </div>
        </section>
      )}

      {/* Filters */}
      <section
        aria-label="Notification filters"
        className="grid grid-cols-2 gap-2.5 rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm sm:grid-cols-3"
      >
        <select
          aria-label="Filter by type"
          value={typeFilter}
          onChange={(event) => {
            setTypeFilter(event.target.value as NotificationType | "");
            setPage(1);
          }}
          className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
        >
          <option value="">All types</option>
          <option value="EXPIRY">Expiry alerts</option>
          <option value="LOW_STOCK">Low stock</option>
          <option value="OUT_OF_STOCK">Out of stock</option>
          <option value="PREDICTED_DEPLETION">Predicted run-out</option>
        </select>

        <select
          aria-label="Filter by read status"
          value={readFilter}
          onChange={(event) => {
            setReadFilter(event.target.value as ReadFilter);
            setPage(1);
          }}
          className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
        >
          <option value="all">All statuses</option>
          <option value="unread">Unread only</option>
          <option value="read">Read only</option>
        </select>

        <select
          aria-label="Sort by date"
          value={sortOrder}
          onChange={(event) => {
            setSortOrder(event.target.value as SortOrder);
            setPage(1);
          }}
          className="col-span-2 h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:col-span-1 sm:text-sm"
        >
          <option value="desc">Newest first</option>
          <option value="asc">Oldest first</option>
        </select>
      </section>

      {error && <ErrorBanner message={error} onRetry={() => void loadNotifications()} />}

      {isLoading && !data ? (
        <LoadingSpinner label="Loading notifications…" />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<BellIcon className="h-6 w-6" />}
          title={hasFilters ? "No matching notifications" : "No notifications yet"}
          description={
            hasFilters
              ? "Try adjusting your type or read-status filter."
              : "Click \"Check alerts\" to scan your household inventory for expiry or stock issues."
          }
          action={
            hasFilters ? (
              <button
                type="button"
                onClick={() => {
                  setTypeFilter("");
                  setReadFilter("all");
                  setPage(1);
                }}
                className="inline-flex h-10 items-center rounded-xl border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50"
              >
                Clear filters
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void handleGenerate()}
                className="inline-flex h-10 items-center rounded-xl bg-emerald-700 px-4 text-sm font-semibold text-white hover:bg-emerald-800"
              >
                Check alerts
              </button>
            )
          }
        />
      ) : (
        <div className="space-y-4">
          <ul className="space-y-2.5">
            {items.map((item) => {
              const style = getNotificationStyle(item);
              return (
                <li
                  key={item.id}
                  className={`flex flex-col gap-3 rounded-2xl border border-l-4 border-stone-200/80 p-4 shadow-sm sm:flex-row sm:items-start sm:justify-between ${style.borderClass} ${
                    item.is_read ? "bg-stone-50/70 opacity-80" : "bg-white"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => void handleNavigate(item)}
                    className="min-w-0 flex-1 text-left"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${style.badgeClass}`}
                      >
                        <span
                          className={`h-1.5 w-1.5 rounded-full ${style.dotClass}`}
                          aria-hidden="true"
                        />
                        {style.label}
                      </span>
                      {!item.is_read && (
                        <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-semibold text-emerald-800">
                          Unread
                        </span>
                      )}
                      {!item.inventory_item_id && (
                        <span className="rounded-full bg-stone-100 px-2 py-0.5 text-[10px] font-medium text-stone-500">
                          Item deleted
                        </span>
                      )}
                    </div>
                    <p className="mt-2 text-sm font-semibold text-stone-900">{item.title}</p>
                    <p className="mt-0.5 text-sm text-stone-600">{item.message}</p>
                    <p className="mt-1.5 text-xs text-stone-400">
                      {new Date(item.created_at).toLocaleDateString()} ·{" "}
                      {formatRelativeTime(item.created_at)}
                    </p>
                  </button>

                  <div className="flex shrink-0 items-center gap-2">
                    {!item.is_read && (
                      <button
                        type="button"
                        onClick={() => void handleMarkRead(item)}
                        className="rounded-lg border border-stone-200 bg-white px-2.5 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50"
                      >
                        Mark read
                      </button>
                    )}
                    <button
                      type="button"
                      aria-label={`Delete notification: ${item.title}`}
                      onClick={() => void handleDelete(item)}
                      className="flex h-9 w-9 items-center justify-center rounded-lg text-stone-500 transition hover:bg-rose-50 hover:text-rose-700"
                    >
                      <TrashIcon className="h-4 w-4" />
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>

          {data && data.total_pages > 1 && (
            <nav
              aria-label="Pagination"
              className="flex items-center justify-between rounded-2xl border border-stone-200/80 bg-white px-4 py-3 shadow-sm"
            >
              <p className="text-xs text-stone-500 sm:text-sm">
                Page <span className="font-semibold text-stone-900">{data.page}</span> of{" "}
                <span className="font-semibold text-stone-900">{data.total_pages}</span> ({data.total}{" "}
                notifications)
              </p>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={data.page <= 1 || isLoading}
                  onClick={() => setPage((prev) => Math.max(1, prev - 1))}
                  className="inline-flex h-9 items-center rounded-lg border border-stone-200 bg-white px-3 text-xs font-semibold text-stone-700 hover:bg-stone-50 disabled:opacity-40 sm:text-sm"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={data.page >= data.total_pages || isLoading}
                  onClick={() => setPage((prev) => prev + 1)}
                  className="inline-flex h-9 items-center rounded-lg border border-stone-200 bg-white px-3 text-xs font-semibold text-stone-700 hover:bg-stone-50 disabled:opacity-40 sm:text-sm"
                >
                  Next
                </button>
              </div>
            </nav>
          )}
        </div>
      )}
    </div>
  );
}
