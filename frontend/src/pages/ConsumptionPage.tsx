import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState, ErrorBanner, LoadingSpinner } from "../components/EmptyState";
import {
  ActivityIcon,
  HouseholdsIcon,
  PlusIcon,
  SearchIcon,
  TrashIcon,
} from "../components/Icons";
import { ConsumptionIntelligenceSection } from "../components/ConsumptionIntelligenceSection";
import { RecordConsumptionModal } from "../components/RecordConsumptionModal";
import { useHouseholds } from "../context/HouseholdContext";
import { useToast } from "../context/ToastContext";
import { getApiErrorMessage } from "../lib/api";
import { formatQuantity, formatRelativeTime } from "../lib/format";
import {
  deleteConsumptionRecord,
  getConsumptionSummary,
  listConsumption,
  recordConsumption,
} from "../services/consumptionService";
import { CATEGORIES } from "../types/api";
import type {
  ConsumptionCreatePayload,
  ConsumptionListResponse,
  ConsumptionRecord,
  ConsumptionSortBy,
  ConsumptionSummary,
  ItemCategory,
  SortOrder,
} from "../types/api";

export function ConsumptionPage() {
  const { activeHousehold, isLoading: householdLoading } = useHouseholds();
  const toast = useToast();
  const [searchParams] = useSearchParams();

  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [category, setCategory] = useState<ItemCategory | "">("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [sortBy, setSortBy] = useState<ConsumptionSortBy>("consumed_at");
  const [sortOrder, setSortOrder] = useState<SortOrder>("desc");
  const [page, setPage] = useState(1);
  const pageSize = 20;

  const [data, setData] = useState<ConsumptionListResponse | null>(null);
  const [summary, setSummary] = useState<ConsumptionSummary | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<"history" | "intelligence">(() =>
    searchParams.get("tab") === "intelligence" ? "intelligence" : "history",
  );
  const [intelligenceRefresh, setIntelligenceRefresh] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [deletingRecord, setDeletingRecord] = useState<ConsumptionRecord | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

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

  const loadConsumption = useCallback(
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
          listConsumption(
            activeHousehold.id,
            {
              search: debouncedSearch,
              category,
              start_date: startDate || undefined,
              end_date: endDate || undefined,
              sort_by: sortBy,
              sort_order: sortOrder,
              page,
              page_size: pageSize,
            },
            signal,
          ),
          getConsumptionSummary(
            activeHousehold.id,
            {
              category,
              start_date: startDate || undefined,
              end_date: endDate || undefined,
            },
            signal,
          ),
        ]);
        setData(listData);
        setSummary(summaryData);
      } catch (err) {
        if (signal?.aborted) return;
        setError(getApiErrorMessage(err, "Unable to load consumption history."));
      } finally {
        if (!signal?.aborted) setIsLoading(false);
      }
    },
    [activeHousehold, debouncedSearch, category, startDate, endDate, sortBy, sortOrder, page],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadConsumption(controller.signal);
    return () => controller.abort();
  }, [loadConsumption]);

  const handleRecord = async (payload: ConsumptionCreatePayload) => {
    if (!activeHousehold) return;
    const created = await recordConsumption(activeHousehold.id, payload);
    toast.success(
      `Recorded ${formatQuantity(created.quantity_consumed)} ${created.unit} of ${created.item_name}.`,
    );
    setPage(1);
    setIntelligenceRefresh((prev) => prev + 1);
    await loadConsumption();
  };

  const handleDeleteConfirm = async () => {
    if (!activeHousehold || !deletingRecord) return;
    setIsDeleting(true);
    try {
      await deleteConsumptionRecord(activeHousehold.id, deletingRecord.id);
      toast.success("Deleted consumption record (pantry stock unchanged).");
      setDeletingRecord(null);
      if (data && data.items.length === 1 && page > 1) {
        setPage(page - 1);
      } else {
        await loadConsumption();
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to delete consumption record."));
    } finally {
      setIsDeleting(false);
    }
  };

  const clearFilters = () => {
    setSearchInput("");
    setDebouncedSearch("");
    setCategory("");
    setStartDate("");
    setEndDate("");
    setSortBy("consumed_at");
    setSortOrder("desc");
    setPage(1);
  };

  if (householdLoading) {
    return <LoadingSpinner label="Loading households…" />;
  }

  if (!activeHousehold) {
    return (
      <div className="space-y-6">
        <header>
          <h1 className="text-2xl font-bold tracking-tight text-stone-900">Consumption</h1>
        </header>
        <EmptyState
          icon={<HouseholdsIcon className="h-6 w-6" />}
          title="No household selected"
          description="Create or join a household first to record and track grocery usage."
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
  const hasFilters = Boolean(debouncedSearch || category || startDate || endDate);
  const unitEntries = Object.entries(summary?.quantity_by_unit ?? {});

  return (
    <div className="space-y-5">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="text-xs font-semibold tracking-wider text-emerald-700 uppercase">
            {activeHousehold.name}
          </p>
          <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-stone-900">Consumption</h1>
          <p className="mt-0.5 text-xs text-stone-500">
            Track what your household uses. Deleting a record does not restore inventory stock.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setModalOpen(true)}
          className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-800"
        >
          <PlusIcon className="h-4 w-4" />
          Record consumption
        </button>
      </header>

      <div className="inline-flex rounded-xl bg-stone-100 p-1">
        <button
          type="button"
          onClick={() => setActiveTab("history")}
          className={`rounded-lg px-4 py-2 text-sm font-semibold transition ${
            activeTab === "history"
              ? "bg-white text-stone-900 shadow-sm"
              : "text-stone-600 hover:text-stone-900"
          }`}
        >
          History
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("intelligence")}
          className={`rounded-lg px-4 py-2 text-sm font-semibold transition ${
            activeTab === "intelligence"
              ? "bg-white text-stone-900 shadow-sm"
              : "text-stone-600 hover:text-stone-900"
          }`}
        >
          Intelligence
        </button>
      </div>

      {activeTab === "intelligence" ? (
        <ConsumptionIntelligenceSection
          householdId={activeHousehold.id}
          refreshSignal={intelligenceRefresh}
          onConsumptionChanged={() => void loadConsumption()}
        />
      ) : (
        <>

      {/* Summary */}
      {summary && (
        <section
          aria-label="Consumption summary"
          className="grid gap-3 rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm sm:grid-cols-2"
        >
          <div>
            <p className="text-xs font-medium text-stone-500">Recorded entries</p>
            <p className="mt-1 text-3xl font-bold tabular-nums text-stone-900">
              {summary.total_records}
            </p>
            {unitEntries.length > 0 && (
              <div className="mt-3 flex flex-wrap gap-2">
                {unitEntries.map(([unit, qty]) => (
                  <span
                    key={unit}
                    className="inline-flex items-center gap-1 rounded-lg bg-stone-100 px-2.5 py-1 text-xs font-medium text-stone-700"
                  >
                    <span className="font-semibold tabular-nums text-stone-900">
                      {formatQuantity(qty)}
                    </span>
                    {unit}
                  </span>
                ))}
              </div>
            )}
          </div>

          <div className="border-t border-stone-100 pt-3 sm:border-t-0 sm:border-l sm:pt-0 sm:pl-5">
            <p className="text-xs font-semibold tracking-wider text-stone-400 uppercase">
              Most used
            </p>
            {summary.top_items.length === 0 ? (
              <p className="mt-2 text-xs text-stone-500">No consumption recorded in this range.</p>
            ) : (
              <ul className="mt-2 space-y-1.5 text-sm">
                {summary.top_items.slice(0, 3).map((top) => (
                  <li key={`${top.item_name}-${top.unit}`} className="flex items-center justify-between gap-2">
                    <span className="truncate font-medium text-stone-800">{top.item_name}</span>
                    <span className="shrink-0 text-xs font-semibold tabular-nums text-stone-600">
                      {formatQuantity(top.total_quantity)} {top.unit}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      )}

      {/* Search & Filters */}
      <section
        aria-label="Consumption filters"
        className="space-y-3 rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm"
      >
        <div className="relative">
          <SearchIcon className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-stone-400" />
          <input
            type="search"
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            placeholder="Search consumed items…"
            aria-label="Search consumed items"
            className="h-11 w-full rounded-xl border border-stone-200 bg-stone-50 pr-4 pl-10 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:bg-white focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
          <select
            aria-label="Filter by category"
            value={category}
            onChange={(event) => {
              setCategory(event.target.value as ItemCategory | "");
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
          >
            <option value="">All categories</option>
            {CATEGORIES.map((cat) => (
              <option key={cat} value={cat}>
                {cat}
              </option>
            ))}
          </select>

          <input
            type="date"
            aria-label="Start date"
            value={startDate}
            onChange={(event) => {
              setStartDate(event.target.value);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
          />

          <input
            type="date"
            aria-label="End date"
            value={endDate}
            onChange={(event) => {
              setEndDate(event.target.value);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
          />

          <select
            aria-label="Sort consumption by"
            value={sortBy}
            onChange={(event) => {
              setSortBy(event.target.value as ConsumptionSortBy);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
          >
            <option value="consumed_at">Sort: Consumed</option>
            <option value="item_name">Sort: Item</option>
            <option value="quantity_consumed">Sort: Quantity</option>
            <option value="created_at">Sort: Logged</option>
          </select>

          <select
            aria-label="Sort direction"
            value={sortOrder}
            onChange={(event) => {
              setSortOrder(event.target.value as SortOrder);
              setPage(1);
            }}
            className="col-span-2 h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:col-span-1 sm:text-sm"
          >
            <option value="desc">Descending</option>
            <option value="asc">Ascending</option>
          </select>
        </div>

        {hasFilters && (
          <div className="flex items-center justify-between pt-1 text-xs text-stone-500">
            <span>{data?.total ?? 0} matching records</span>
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

      {error && <ErrorBanner message={error} onRetry={() => void loadConsumption()} />}

      {isLoading && !data ? (
        <LoadingSpinner label="Loading consumption history…" />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<ActivityIcon className="h-6 w-6" />}
          title={hasFilters ? "No matching records" : "No consumption recorded yet"}
          description={
            hasFilters
              ? "Try adjusting your search or date range filters."
              : "Log grocery usage here to keep pantry quantities up to date and view history."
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
              <button
                type="button"
                onClick={() => setModalOpen(true)}
                className="inline-flex h-11 items-center gap-2 rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white hover:bg-emerald-800"
              >
                <PlusIcon className="h-4 w-4" />
                Record first usage
              </button>
            )
          }
        />
      ) : (
        <div className="space-y-4">
          <ul className="space-y-2.5">
            {items.map((record) => (
              <li
                key={record.id}
                className="flex items-start justify-between gap-3 rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="truncate text-sm font-semibold text-stone-900">
                      {record.item_name}
                    </p>
                    <span className="inline-flex items-center rounded-full bg-stone-100 px-2 py-0.5 text-[11px] font-medium text-stone-600 ring-1 ring-stone-200/80 ring-inset">
                      {record.category}
                    </span>
                    {!record.inventory_item_id && (
                      <span className="rounded-full bg-stone-100 px-2 py-0.5 text-[10px] font-medium text-stone-500">
                        Removed from pantry
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-xs font-medium text-stone-700 tabular-nums">
                    Used {formatQuantity(record.quantity_consumed)} {record.unit}
                    <span className="ml-2 font-normal text-stone-400">
                      · {new Date(record.consumed_at).toLocaleDateString()} (
                      {formatRelativeTime(record.consumed_at)})
                    </span>
                  </p>
                  {record.notes && <p className="mt-1 text-xs text-stone-500">{record.notes}</p>}
                </div>

                <button
                  type="button"
                  aria-label={`Delete consumption record for ${record.item_name}`}
                  onClick={() => setDeletingRecord(record)}
                  className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-stone-500 transition hover:bg-rose-50 hover:text-rose-700"
                >
                  <TrashIcon className="h-4 w-4" />
                </button>
              </li>
            ))}
          </ul>

          {data && data.total_pages > 1 && (
            <nav
              aria-label="Pagination"
              className="flex items-center justify-between rounded-2xl border border-stone-200/80 bg-white px-4 py-3 shadow-sm"
            >
              <p className="text-xs text-stone-500 sm:text-sm">
                Page <span className="font-semibold text-stone-900">{data.page}</span> of{" "}
                <span className="font-semibold text-stone-900">{data.total_pages}</span> ({data.total}{" "}
                records)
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
        </>
      )}

      <RecordConsumptionModal
        open={modalOpen}
        householdId={activeHousehold.id}
        onClose={() => setModalOpen(false)}
        onSubmit={handleRecord}
      />

      <ConfirmDialog
        open={Boolean(deletingRecord)}
        title="Delete consumption record?"
        description={`Remove the usage record for "${deletingRecord?.item_name ?? ""}". Deleting this record will NOT restore pantry inventory quantity.`}
        confirmLabel="Delete record"
        isBusy={isDeleting}
        onCancel={() => setDeletingRecord(null)}
        onConfirm={() => void handleDeleteConfirm()}
      />
    </div>
  );
}
