import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { EmptyState, ErrorBanner, LoadingSpinner } from "../components/EmptyState";
import { HouseholdsIcon, ReceiptIcon, ScanIcon, SearchIcon } from "../components/Icons";
import { Modal } from "../components/Modal";
import { useHouseholds } from "../context/HouseholdContext";
import { getApiErrorMessage } from "../lib/api";
import { formatExpiryDate, formatQuantity } from "../lib/format";
import { getItemPriceHistory, getPriceSummary, listPriceHistory } from "../services/priceService";
import type {
  ItemPriceHistoryResponse,
  PriceSummary,
  ReceiptPriceListResponse,
} from "../types/api";

function formatMoney(value: string | null | undefined): string {
  if (value === null || value === undefined) return "—";
  const num = Number(value);
  if (!Number.isFinite(num)) return value;
  return num.toFixed(2);
}

export function PriceHistoryPage() {
  const { activeHousehold, isLoading: householdLoading } = useHouseholds();

  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [storeFilter, setStoreFilter] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [page, setPage] = useState(1);
  const pageSize = 20;

  const [data, setData] = useState<ReceiptPriceListResponse | null>(null);
  const [summary, setSummary] = useState<PriceSummary | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [selectedItemName, setSelectedItemName] = useState<string | null>(null);
  const [itemDetail, setItemDetail] = useState<ItemPriceHistoryResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchInput.trim());
      setPage(1);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    setPage(1);
  }, [activeHousehold?.id]);

  const loadPrices = useCallback(
    async (signal?: AbortSignal) => {
      if (!activeHousehold) {
        setData(null);
        setSummary(null);
        return;
      }
      setIsLoading(true);
      setError(null);
      try {
        const [listRes, summaryRes] = await Promise.all([
          listPriceHistory(
            activeHousehold.id,
            {
              search: debouncedSearch,
              store_name: storeFilter.trim(),
              start_date: startDate || undefined,
              end_date: endDate || undefined,
              page,
              page_size: pageSize,
            },
            signal,
          ),
          getPriceSummary(
            activeHousehold.id,
            {
              start_date: startDate || undefined,
              end_date: endDate || undefined,
            },
            signal,
          ),
        ]);
        setData(listRes);
        setSummary(summaryRes);
      } catch (err) {
        if (signal?.aborted) return;
        setError(getApiErrorMessage(err, "Unable to load receipt price history."));
      } finally {
        if (!signal?.aborted) setIsLoading(false);
      }
    },
    [activeHousehold, debouncedSearch, storeFilter, startDate, endDate, page],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadPrices(controller.signal);
    return () => controller.abort();
  }, [loadPrices]);

  const openItemDetail = async (itemName: string) => {
    if (!activeHousehold) return;
    setSelectedItemName(itemName);
    setItemDetail(null);
    setDetailError(null);
    setDetailLoading(true);
    try {
      const detail = await getItemPriceHistory(activeHousehold.id, itemName);
      setItemDetail(detail);
    } catch (err) {
      setDetailError(getApiErrorMessage(err, "Unable to load item price history."));
    } finally {
      setDetailLoading(false);
    }
  };

  const clearFilters = () => {
    setSearchInput("");
    setDebouncedSearch("");
    setStoreFilter("");
    setStartDate("");
    setEndDate("");
    setPage(1);
  };

  if (householdLoading) {
    return <LoadingSpinner label="Loading households…" />;
  }

  if (!activeHousehold) {
    return (
      <div className="space-y-6">
        <header>
          <h1 className="text-2xl font-bold tracking-tight text-stone-900">Price History</h1>
        </header>
        <EmptyState
          icon={<HouseholdsIcon className="h-6 w-6" />}
          title="No household selected"
          description="Create or join a household first to track grocery prices from scanned receipts."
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

  const hasFilters = Boolean(debouncedSearch || storeFilter.trim() || startDate || endDate);
  const items = data?.items ?? [];

  return (
    <div className="space-y-5">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="text-xs font-semibold tracking-wider text-emerald-700 uppercase">
            {activeHousehold.name}
          </p>
          <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-stone-900">Price History</h1>
          <p className="mt-0.5 text-xs text-stone-500">
            Prices captured automatically when you confirm scanned grocery receipts.
          </p>
        </div>
        <Link
          to="/document-scanner"
          className="inline-flex h-10 items-center justify-center gap-2 rounded-xl bg-emerald-700 px-4 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-800"
        >
          <ScanIcon className="h-4 w-4" />
          Scan receipt
        </Link>
      </header>

      {/* Summary Strip */}
      {summary && (
        <section aria-label="Price summary" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div className="rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm">
            <p className="text-xs font-medium text-stone-500">Total spend</p>
            <p className="mt-1.5 text-2xl font-bold tabular-nums text-stone-900">
              {formatMoney(summary.total_spend)}
            </p>
            <p className="mt-0.5 text-[11px] text-stone-400">From recorded line totals</p>
          </div>
          <div className="rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm">
            <p className="text-xs font-medium text-stone-500">Price entries</p>
            <p className="mt-1.5 text-2xl font-bold tabular-nums text-stone-900">
              {summary.total_records}
            </p>
          </div>
          <div className="rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm">
            <p className="text-xs font-medium text-stone-500">Unique items</p>
            <p className="mt-1.5 text-2xl font-bold tabular-nums text-stone-900">
              {summary.distinct_items}
            </p>
          </div>
          <div className="rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm">
            <p className="text-xs font-medium text-stone-500">Stores tracked</p>
            <p className="mt-1.5 text-2xl font-bold tabular-nums text-stone-900">
              {summary.distinct_stores}
            </p>
          </div>
        </section>
      )}

      {/* Top Stores */}
      {summary && summary.top_stores.length > 0 && (
        <section className="rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm">
          <h2 className="mb-2.5 text-xs font-semibold tracking-wider text-stone-400 uppercase">
            Top stores
          </h2>
          <div className="flex flex-wrap gap-2">
            {summary.top_stores.map((store) => (
              <button
                key={store.store_name}
                type="button"
                onClick={() => {
                  setStoreFilter(store.store_name);
                  setPage(1);
                }}
                className="inline-flex items-center gap-2 rounded-xl border border-stone-200 bg-stone-50 px-3 py-1.5 text-xs font-medium text-stone-700 transition hover:border-emerald-300 hover:bg-emerald-50/60"
              >
                <span className="font-semibold text-stone-900">{store.store_name}</span>
                <span className="tabular-nums text-stone-500">
                  {formatMoney(store.total_spend)} ({store.record_count})
                </span>
              </button>
            ))}
          </div>
        </section>
      )}

      {/* Filters */}
      <section className="space-y-3 rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm">
        <div className="relative">
          <SearchIcon className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-stone-400" />
          <input
            type="search"
            aria-label="Search items in price history"
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            placeholder="Search items…"
            className="h-10 w-full rounded-xl border border-stone-200 bg-stone-50 pr-4 pl-10 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:bg-white focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <input
            type="text"
            aria-label="Filter by store"
            value={storeFilter}
            onChange={(event) => {
              setStoreFilter(event.target.value);
              setPage(1);
            }}
            placeholder="Store name…"
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs text-stone-800 placeholder:text-stone-400 focus:border-emerald-600 focus:outline-none sm:text-sm"
          />
          <input
            type="date"
            aria-label="Start date"
            value={startDate}
            onChange={(event) => {
              setStartDate(event.target.value);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs text-stone-800 focus:border-emerald-600 focus:outline-none sm:text-sm"
          />
          <input
            type="date"
            aria-label="End date"
            value={endDate}
            onChange={(event) => {
              setEndDate(event.target.value);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs text-stone-800 focus:border-emerald-600 focus:outline-none sm:text-sm"
          />
        </div>

        {hasFilters && (
          <div className="flex items-center justify-between pt-1 text-xs text-stone-500">
            <span>{data?.total ?? 0} matching entries</span>
            <button
              type="button"
              onClick={clearFilters}
              className="font-semibold text-emerald-700 hover:text-emerald-800"
            >
              Clear filters
            </button>
          </div>
        )}
      </section>

      {error && <ErrorBanner message={error} onRetry={() => void loadPrices()} />}

      {isLoading && !data ? (
        <LoadingSpinner label="Loading price history…" />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<ReceiptIcon className="h-6 w-6" />}
          title={hasFilters ? "No matching price entries" : "No receipt prices recorded yet"}
          description={
            hasFilters
              ? "Try clearing or adjusting your search, store, or date filters."
              : "Scan and confirm a receipt with item prices to build your household price history automatically."
          }
          action={
            hasFilters ? (
              <button
                type="button"
                onClick={clearFilters}
                className="inline-flex h-10 items-center rounded-xl border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50"
              >
                Reset filters
              </button>
            ) : (
              <Link
                to="/document-scanner"
                className="inline-flex h-11 items-center gap-2 rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white hover:bg-emerald-800"
              >
                <ScanIcon className="h-4 w-4" />
                Open Document Scanner
              </Link>
            )
          }
        />
      ) : (
        <div className="space-y-4">
          <div className="overflow-hidden rounded-2xl border border-stone-200/80 bg-white shadow-sm">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[600px] divide-y divide-stone-100 text-left text-sm">
                <thead className="bg-stone-50/80 text-xs font-semibold tracking-wider text-stone-500 uppercase">
                  <tr>
                    <th className="px-4 py-3">Item</th>
                    <th className="px-4 py-3">Quantity</th>
                    <th className="px-4 py-3">Unit price</th>
                    <th className="px-4 py-3">Line total</th>
                    <th className="px-4 py-3">Store</th>
                    <th className="px-4 py-3">Purchase date</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-stone-100">
                  {items.map((entry) => (
                    <tr key={entry.id} className="transition hover:bg-stone-50/70">
                      <td className="px-4 py-3">
                        <button
                          type="button"
                          onClick={() => void openItemDetail(entry.item_name)}
                          className="font-semibold text-emerald-800 hover:text-emerald-900 hover:underline"
                        >
                          {entry.item_name}
                        </button>
                      </td>
                      <td className="px-4 py-3 tabular-nums text-stone-700">
                        {entry.quantity ? `${formatQuantity(entry.quantity)} ${entry.unit ?? ""}` : "—"}
                      </td>
                      <td className="px-4 py-3 tabular-nums text-stone-700">
                        {formatMoney(entry.unit_price)}
                      </td>
                      <td className="px-4 py-3 font-medium tabular-nums text-stone-900">
                        {formatMoney(entry.line_total)}
                      </td>
                      <td className="px-4 py-3 text-stone-600">{entry.store_name ?? "—"}</td>
                      <td className="px-4 py-3 text-stone-600">
                        {entry.purchase_date ? formatExpiryDate(entry.purchase_date) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {data && data.total_pages > 1 && (
            <nav
              aria-label="Pagination"
              className="flex items-center justify-between rounded-2xl border border-stone-200/80 bg-white px-4 py-3 shadow-sm"
            >
              <p className="text-xs text-stone-500 sm:text-sm">
                Page <span className="font-semibold text-stone-900">{data.page}</span> of{" "}
                <span className="font-semibold text-stone-900">{data.total_pages}</span> ({data.total}{" "}
                entries)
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

      {/* Item-Specific Price History Modal */}
      <Modal
        open={Boolean(selectedItemName)}
        title={selectedItemName ?? "Item price history"}
        description="Unit price trends across recorded receipts."
        onClose={() => {
          setSelectedItemName(null);
          setItemDetail(null);
          setDetailError(null);
        }}
      >
        {detailLoading ? (
          <LoadingSpinner label="Loading item history…" />
        ) : detailError ? (
          <ErrorBanner message={detailError} />
        ) : itemDetail ? (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
              <div className="rounded-xl bg-stone-50 p-2.5">
                <p className="text-stone-500">Latest</p>
                <p className="mt-0.5 font-semibold tabular-nums text-stone-900">
                  {formatMoney(itemDetail.stats.latest_unit_price)}
                </p>
              </div>
              <div className="rounded-xl bg-stone-50 p-2.5">
                <p className="text-stone-500">Average</p>
                <p className="mt-0.5 font-semibold tabular-nums text-stone-900">
                  {formatMoney(itemDetail.stats.avg_unit_price)}
                </p>
              </div>
              <div className="rounded-xl bg-stone-50 p-2.5">
                <p className="text-stone-500">Min</p>
                <p className="mt-0.5 font-semibold tabular-nums text-emerald-700">
                  {formatMoney(itemDetail.stats.min_unit_price)}
                </p>
              </div>
              <div className="rounded-xl bg-stone-50 p-2.5">
                <p className="text-stone-500">Max</p>
                <p className="mt-0.5 font-semibold tabular-nums text-amber-700">
                  {formatMoney(itemDetail.stats.max_unit_price)}
                </p>
              </div>
            </div>

            <ul className="max-h-64 divide-y divide-stone-100 overflow-y-auto">
              {itemDetail.entries.map((entry) => (
                <li key={entry.id} className="flex items-center justify-between gap-3 py-2.5 text-xs">
                  <div className="min-w-0">
                    <p className="font-medium text-stone-900">
                      {entry.store_name ?? "Unknown store"}
                    </p>
                    <p className="text-stone-500">
                      {entry.purchase_date ? formatExpiryDate(entry.purchase_date) : "Date not set"}
                      {entry.quantity ? ` · ${formatQuantity(entry.quantity)} ${entry.unit ?? ""}` : ""}
                    </p>
                  </div>
                  <div className="shrink-0 text-right tabular-nums">
                    <p className="font-semibold text-stone-900">
                      {formatMoney(entry.unit_price)}/u
                    </p>
                    {entry.line_total && (
                      <p className="text-stone-500">Total {formatMoney(entry.line_total)}</p>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </Modal>
    </div>
  );
}
