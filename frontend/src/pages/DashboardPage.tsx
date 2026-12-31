import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { EmptyState, ErrorBanner, LoadingSpinner } from "../components/EmptyState";
import { ExpiryBadge } from "../components/ExpiryBadge";
import {
  ActivityIcon,
  HouseholdsIcon,
  InventoryIcon,
  PlusIcon,
  ReceiptIcon,
  ScanIcon,
  ShoppingCartIcon,
} from "../components/Icons";
import { StockBadge } from "../components/StockBadge";
import { useHouseholds } from "../context/HouseholdContext";
import { getApiErrorMessage } from "../lib/api";
import {
  CATEGORY_BAR_COLORS,
  formatExpiryDate,
  formatQuantity,
  formatRelativeTime,
} from "../lib/format";
import {
  getConsumptionPredictions,
  listConsumptionSuggestions,
} from "../services/consumptionService";
import { getExpirySummary, getInventorySummary } from "../services/inventoryService";
import { getShoppingListSummary } from "../services/shoppingListService";
import { CATEGORIES } from "../types/api";
import type {
  ConsumptionSuggestion,
  ExpirySummary,
  InventorySummary,
  ItemIntelligence,
  ShoppingListSummary,
} from "../types/api";

export function DashboardPage() {
  const { activeHousehold, isLoading: householdLoading, error: householdError, refreshHouseholds } =
    useHouseholds();
  const [summary, setSummary] = useState<InventorySummary | null>(null);
  const [expirySummary, setExpirySummary] = useState<ExpirySummary | null>(null);
  const [shoppingSummary, setShoppingSummary] = useState<ShoppingListSummary | null>(null);
  const [pendingSuggestions, setPendingSuggestions] = useState<ConsumptionSuggestion[]>([]);
  const [runOutSoon, setRunOutSoon] = useState<ItemIntelligence[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadSummary = useCallback(
    async (signal?: AbortSignal) => {
      if (!activeHousehold) {
        setSummary(null);
        setExpirySummary(null);
        setShoppingSummary(null);
        setPendingSuggestions([]);
        setRunOutSoon([]);
        return;
      }
      setIsLoading(true);
      setError(null);
      try {
        const [stockData, expiryData, shopResult, suggResult, predResult] = await Promise.all([
          getInventorySummary(activeHousehold.id, signal),
          getExpirySummary(activeHousehold.id, signal),
          getShoppingListSummary(activeHousehold.id, signal).catch(() => null),
          listConsumptionSuggestions(activeHousehold.id, "PENDING", signal).catch(() => []),
          getConsumptionPredictions(activeHousehold.id, signal).catch(() => null),
        ]);
        setSummary(stockData);
        setExpirySummary(expiryData);
        setShoppingSummary(shopResult);
        setPendingSuggestions(suggResult);
        const soonItems = (predResult?.items ?? []).filter(
          (item) =>
            item.estimated_days_remaining !== null &&
            item.estimated_days_remaining <= 7 &&
            item.confidence !== "INSUFFICIENT_DATA",
        );
        setRunOutSoon(soonItems.slice(0, 4));
      } catch (err) {
        if (signal?.aborted) return;
        setError(getApiErrorMessage(err, "Unable to load dashboard summary."));
      } finally {
        if (!signal?.aborted) setIsLoading(false);
      }
    },
    [activeHousehold],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadSummary(controller.signal);
    return () => controller.abort();
  }, [loadSummary]);

  if (householdLoading) {
    return <LoadingSpinner label="Loading households…" />;
  }

  if (householdError) {
    return <ErrorBanner message={householdError} onRetry={() => void refreshHouseholds()} />;
  }

  if (!activeHousehold) {
    return (
      <div className="space-y-6">
        <header>
          <h1 className="text-2xl font-bold tracking-tight text-stone-900">Dashboard</h1>
          <p className="mt-1 text-sm text-stone-500">Overview of your household pantry.</p>
        </header>
        <EmptyState
          icon={<HouseholdsIcon className="h-6 w-6" />}
          title="Create your first household"
          description="Set up a household pantry to start tracking groceries and sharing inventory with family or roommates."
          action={
            <Link
              to="/households"
              className="inline-flex h-11 items-center gap-2 rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white shadow-sm hover:bg-emerald-800"
            >
              <PlusIcon className="h-4 w-4" />
              Go to Households
            </Link>
          }
        />
      </div>
    );
  }

  const totalItems = summary?.total_items ?? 0;
  const maxCategoryCount = Math.max(
    1,
    ...CATEGORIES.map((category) => summary?.category_counts[category] ?? 0),
  );
  const unitEntries = Object.entries(summary?.quantity_by_unit ?? {});

  return (
    <div className="space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="text-xs font-semibold tracking-wider text-emerald-700 uppercase">
            {activeHousehold.name}
          </p>
          <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-stone-900">Dashboard</h1>
        </div>
        <Link
          to="/inventory"
          className="inline-flex h-10 items-center justify-center gap-2 rounded-xl bg-emerald-700 px-4 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-800"
        >
          <InventoryIcon className="h-4 w-4" />
          Manage inventory
        </Link>
      </header>

      {error && <ErrorBanner message={error} onRetry={() => void loadSummary()} />}

      {isLoading && !summary ? (
        <LoadingSpinner label="Loading pantry summary…" />
      ) : summary ? (
        <>
          {/* Summary KPI Cards */}
          <section aria-label="Stock summary" className="grid grid-cols-2 gap-3 lg:grid-cols-4 lg:gap-4">
            <div className="rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm sm:p-5">
              <p className="text-xs font-medium text-stone-500">Total items</p>
              <p className="mt-2 text-3xl font-bold tracking-tight text-stone-900">
                {summary.total_items}
              </p>
              <p className="mt-1 text-xs text-stone-400">Tracked in pantry</p>
            </div>

            <div className="rounded-2xl border border-emerald-200/70 bg-emerald-50/40 p-4 shadow-sm sm:p-5">
              <p className="text-xs font-medium text-emerald-800">In stock</p>
              <p className="mt-2 text-3xl font-bold tracking-tight text-emerald-700">
                {summary.in_stock_count}
              </p>
              <p className="mt-1 text-xs text-emerald-700/70">Above minimum</p>
            </div>

            <div className="rounded-2xl border border-amber-200/80 bg-amber-50/50 p-4 shadow-sm sm:p-5">
              <p className="text-xs font-medium text-amber-800">Low stock</p>
              <p className="mt-2 text-3xl font-bold tracking-tight text-amber-700">
                {summary.low_stock_count}
              </p>
              <p className="mt-1 text-xs text-amber-800/70">At or below minimum</p>
            </div>

            <div className="rounded-2xl border border-rose-200/80 bg-rose-50/40 p-4 shadow-sm sm:p-5">
              <p className="text-xs font-medium text-rose-800">Out of stock</p>
              <p className="mt-2 text-3xl font-bold tracking-tight text-rose-700">
                {summary.out_of_stock_count}
              </p>
              <p className="mt-1 text-xs text-rose-700/70">Empty right now</p>
            </div>
          </section>

          {/* Compact Action Center */}
          <section
            aria-label="Action center"
            className="rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm"
          >
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <h2 className="text-base font-semibold text-stone-900">Action center</h2>
                <p className="text-xs text-stone-500">
                  Quick tasks and signals from your pantry, shopping list, and forecasts.
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Link
                  to="/document-scanner"
                  className="inline-flex h-9 items-center gap-1.5 rounded-xl bg-emerald-700 px-3.5 text-xs font-semibold text-white transition hover:bg-emerald-800"
                >
                  <ScanIcon className="h-3.5 w-3.5" />
                  Scan receipt
                </Link>
                <Link
                  to="/consumption"
                  className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-stone-200 bg-white px-3.5 text-xs font-semibold text-stone-700 transition hover:bg-stone-50"
                >
                  <ActivityIcon className="h-3.5 w-3.5" />
                  Log usage
                </Link>
                <Link
                  to="/prices"
                  className="inline-flex h-9 items-center gap-1.5 rounded-xl border border-stone-200 bg-white px-3.5 text-xs font-semibold text-stone-700 transition hover:bg-stone-50"
                >
                  <ReceiptIcon className="h-3.5 w-3.5" />
                  Prices
                </Link>
              </div>
            </div>

            <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
              <Link
                to="/consumption?tab=intelligence"
                className="flex flex-col justify-between rounded-xl border border-stone-200/80 bg-stone-50/70 p-3.5 transition hover:border-emerald-300"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-stone-600">Pending suggestions</span>
                  <ActivityIcon className="h-4 w-4 text-emerald-700" />
                </div>
                <p className="mt-1.5 text-2xl font-bold tabular-nums text-stone-900">
                  {pendingSuggestions.length}
                </p>
                <p className="mt-0.5 text-[11px] text-stone-500">
                  {pendingSuggestions.length > 0
                    ? "Ready to confirm or edit"
                    : "No unconfirmed usage prompts"}
                </p>
              </Link>

              <Link
                to="/consumption?tab=intelligence"
                className="flex flex-col justify-between rounded-xl border border-stone-200/80 bg-stone-50/70 p-3.5 transition hover:border-amber-300"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-stone-600">Predicted run-out (≤7d)</span>
                  <InventoryIcon className="h-4 w-4 text-amber-700" />
                </div>
                <p className="mt-1.5 text-2xl font-bold tabular-nums text-stone-900">
                  {runOutSoon.length}
                </p>
                <p className="mt-0.5 truncate text-[11px] text-stone-500">
                  {runOutSoon.length > 0
                    ? runOutSoon
                        .map((i) => `${i.item_name} (~${i.estimated_days_remaining}d)`)
                        .join(", ")
                    : "No imminent depletion forecasts"}
                </p>
              </Link>

              <Link
                to="/shopping-list"
                className="flex flex-col justify-between rounded-xl border border-stone-200/80 bg-stone-50/70 p-3.5 transition hover:border-emerald-300"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-medium text-stone-600">Pending shopping</span>
                  <ShoppingCartIcon className="h-4 w-4 text-emerald-700" />
                </div>
                <p className="mt-1.5 text-2xl font-bold tabular-nums text-stone-900">
                  {shoppingSummary?.pending_count ?? 0}
                </p>
                <p className="mt-0.5 text-[11px] text-stone-500">
                  {(shoppingSummary?.purchased_count ?? 0) > 0
                    ? `${shoppingSummary?.purchased_count} purchased ready to review`
                    : "Items to pick up"}
                </p>
              </Link>
            </div>
          </section>

          {/* Expiry Overview */}
          {expirySummary && (
            <section
              aria-label="Expiry overview"
              className="rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-stone-900">Expiry overview</h2>
                  <p className="text-xs text-stone-500">
                    {expirySummary.total_with_expiry} tracked · {expirySummary.no_expiry_count} without expiry · as of {formatExpiryDate(expirySummary.as_of_date)} ({expirySummary.timezone})
                  </p>
                </div>
                <Link
                  to="/inventory?sort_by=expiry_date&sort_order=asc"
                  className="text-xs font-semibold text-emerald-700 hover:text-emerald-800"
                >
                  View by expiry
                </Link>
              </div>

              <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
                <Link
                  to="/inventory?expiry_status=EXPIRED"
                  className="rounded-xl border border-rose-200/80 bg-rose-50/60 p-3.5 transition hover:border-rose-300"
                >
                  <p className="text-xs font-medium text-rose-800">Expired</p>
                  <p className="mt-1 text-2xl font-bold tabular-nums text-rose-700">
                    {expirySummary.expired_count}
                  </p>
                </Link>
                <Link
                  to="/inventory?expiry_status=EXPIRING_TODAY"
                  className="rounded-xl border border-orange-200/80 bg-orange-50/60 p-3.5 transition hover:border-orange-300"
                >
                  <p className="text-xs font-medium text-orange-800">Today</p>
                  <p className="mt-1 text-2xl font-bold tabular-nums text-orange-700">
                    {expirySummary.expiring_today_count}
                  </p>
                </Link>
                <Link
                  to="/inventory?expiry_status=EXPIRING_SOON"
                  className="rounded-xl border border-amber-200/80 bg-amber-50/60 p-3.5 transition hover:border-amber-300"
                >
                  <p className="text-xs font-medium text-amber-800">Within 7 days</p>
                  <p className="mt-1 text-2xl font-bold tabular-nums text-amber-700">
                    {expirySummary.expiring_within_7_days_count}
                  </p>
                </Link>
                <div className="rounded-xl border border-stone-200/80 bg-stone-50 p-3.5">
                  <p className="text-xs font-medium text-stone-600">Within 30 days</p>
                  <p className="mt-1 text-2xl font-bold tabular-nums text-stone-900">
                    {expirySummary.expiring_within_30_days_count}
                  </p>
                </div>
              </div>

              <div className="mt-5 border-t border-stone-100 pt-4">
                <h3 className="text-xs font-semibold tracking-wider text-stone-400 uppercase">
                  Upcoming expiry
                </h3>
                {expirySummary.upcoming_items.length === 0 ? (
                  <p className="mt-3 text-sm text-stone-500">
                    No upcoming expiry dates tracked yet. Add expiry dates in Inventory to monitor freshness.
                  </p>
                ) : (
                  <ul className="mt-3 divide-y divide-stone-100">
                    {expirySummary.upcoming_items.map((item) => (
                      <li
                        key={item.id}
                        className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
                      >
                        <div className="min-w-0">
                          <p className="truncate text-sm font-semibold text-stone-900">
                            {item.name}
                          </p>
                          <p className="text-xs text-stone-500">
                            {item.category} · {formatQuantity(item.quantity)} {item.unit}
                          </p>
                        </div>
                        <div className="flex shrink-0 flex-col items-end gap-1">
                          <span className="text-xs font-semibold text-stone-700">
                            {formatExpiryDate(item.expiry_date)}
                          </span>
                          <ExpiryBadge status={item.expiry_status} />
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </section>
          )}

          <div className="grid gap-5 lg:grid-cols-5">
            {/* Category Breakdown */}
            <section className="rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm lg:col-span-3">
              <div className="flex items-center justify-between">
                <h2 className="text-base font-semibold text-stone-900">Categories</h2>
                <span className="text-xs text-stone-500">{totalItems} items total</span>
              </div>

              <div className="mt-4 space-y-3">
                {CATEGORIES.map((category) => {
                  const count = summary.category_counts[category] ?? 0;
                  const widthPct = totalItems === 0 ? 0 : Math.round((count / maxCategoryCount) * 100);
                  const barColor = CATEGORY_BAR_COLORS[category] ?? "bg-stone-400";
                  return (
                    <div key={category}>
                      <div className="mb-1 flex items-center justify-between text-sm">
                        <Link
                          to={`/inventory?category=${encodeURIComponent(category)}`}
                          className="font-medium text-stone-700 hover:text-emerald-700"
                        >
                          {category}
                        </Link>
                        <span className="tabular-nums text-stone-500">{count}</span>
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-full bg-stone-100">
                        <div
                          className={`h-full rounded-full transition-all duration-300 ${barColor}`}
                          style={{ width: `${widthPct}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>

              {unitEntries.length > 0 && (
                <div className="mt-6 border-t border-stone-100 pt-4">
                  <p className="mb-2.5 text-xs font-semibold tracking-wider text-stone-400 uppercase">
                    Quantity totals by unit
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {unitEntries.map(([unit, totalQty]) => (
                      <span
                        key={unit}
                        className="inline-flex items-center gap-1 rounded-lg bg-stone-100 px-2.5 py-1 text-xs font-medium text-stone-700"
                      >
                        <span className="font-semibold tabular-nums text-stone-900">
                          {formatQuantity(totalQty)}
                        </span>
                        {unit}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </section>

            {/* Recently Updated */}
            <section className="rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm lg:col-span-2">
              <div className="flex items-center justify-between">
                <h2 className="text-base font-semibold text-stone-900">Recently updated</h2>
                <Link
                  to="/inventory"
                  className="text-xs font-semibold text-emerald-700 hover:text-emerald-800"
                >
                  View all
                </Link>
              </div>

              {summary.recently_updated.length === 0 ? (
                <p className="mt-6 text-center text-sm text-stone-500">
                  No items added yet. Add groceries in Inventory to see activity here.
                </p>
              ) : (
                <ul className="mt-4 divide-y divide-stone-100">
                  {summary.recently_updated.map((item) => (
                    <li key={item.id} className="flex items-start justify-between gap-3 py-3 first:pt-0 last:pb-0">
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold text-stone-900">{item.name}</p>
                        <p className="mt-0.5 text-xs text-stone-500">
                          {item.category} · {formatRelativeTime(item.updated_at)}
                        </p>
                      </div>
                      <div className="flex shrink-0 flex-col items-end gap-1">
                        <span className="text-sm font-semibold tabular-nums text-stone-900">
                          {formatQuantity(item.quantity)} {item.unit}
                        </span>
                        <StockBadge status={item.stock_status} />
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        </>
      ) : null}
    </div>
  );
}
