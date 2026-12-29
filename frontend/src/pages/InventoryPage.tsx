import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState, ErrorBanner, LoadingSpinner } from "../components/EmptyState";
import {
  EditIcon,
  HouseholdsIcon,
  InventoryIcon,
  MinusIcon,
  PlusIcon,
  SearchIcon,
  TrashIcon,
} from "../components/Icons";
import { InventoryItemModal } from "../components/InventoryItemModal";
import { StockBadge } from "../components/StockBadge";
import { useHouseholds } from "../context/HouseholdContext";
import { useToast } from "../context/ToastContext";
import { getApiErrorMessage } from "../lib/api";
import { formatQuantity, formatRelativeTime } from "../lib/format";
import {
  adjustInventoryQuantity,
  createInventoryItem,
  deleteInventoryItem,
  listInventory,
  updateInventoryItem,
} from "../services/inventoryService";
import { CATEGORIES } from "../types/api";
import type {
  InventoryItem,
  InventoryItemPayload,
  InventoryListResponse,
  InventorySortBy,
  ItemCategory,
  SortOrder,
} from "../types/api";

type StockFilter = "all" | "low" | "in_stock";

function parseInitialCategory(value: string | null): ItemCategory | "" {
  if (!value) return "";
  return (CATEGORIES as readonly string[]).includes(value) ? (value as ItemCategory) : "";
}

export function InventoryPage() {
  const { activeHousehold, isLoading: householdLoading } = useHouseholds();
  const toast = useToast();
  const [searchParams] = useSearchParams();

  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [category, setCategory] = useState<ItemCategory | "">(() =>
    parseInitialCategory(searchParams.get("category")),
  );
  const [stockFilter, setStockFilter] = useState<StockFilter>("all");
  const [sortBy, setSortBy] = useState<InventorySortBy>("updated_at");
  const [sortOrder, setSortOrder] = useState<SortOrder>("desc");
  const [page, setPage] = useState(1);
  const pageSize = 12;

  const [data, setData] = useState<InventoryListResponse | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyItemId, setBusyItemId] = useState<string | null>(null);

  const [modalOpen, setModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<InventoryItem | null>(null);
  const [deletingItem, setDeletingItem] = useState<InventoryItem | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

  // Debounce search input to avoid unnecessary API calls while typing.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchInput.trim());
      setPage(1);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  // Reset pagination when switching households.
  useEffect(() => {
    setPage(1);
  }, [activeHousehold?.id]);

  const loadItems = useCallback(
    async (signal?: AbortSignal) => {
      if (!activeHousehold) {
        setData(null);
        return;
      }
      setIsLoading(true);
      setError(null);
      try {
        const result = await listInventory(
          activeHousehold.id,
          {
            search: debouncedSearch,
            category,
            low_stock: stockFilter === "all" ? null : stockFilter === "low",
            sort_by: sortBy,
            sort_order: sortOrder,
            page,
            page_size: pageSize,
          },
          signal,
        );
        setData(result);
      } catch (err) {
        if (signal?.aborted) return;
        setError(getApiErrorMessage(err, "Unable to load inventory items."));
      } finally {
        if (!signal?.aborted) setIsLoading(false);
      }
    },
    [activeHousehold, debouncedSearch, category, stockFilter, sortBy, sortOrder, page],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadItems(controller.signal);
    return () => controller.abort();
  }, [loadItems]);

  const handleSaveItem = async (payload: InventoryItemPayload) => {
    if (!activeHousehold) return;
    if (editingItem) {
      await updateInventoryItem(activeHousehold.id, editingItem.id, payload);
      toast.success(`Updated ${payload.name}.`);
    } else {
      await createInventoryItem(activeHousehold.id, payload);
      toast.success(`Added ${payload.name} to pantry.`);
      setPage(1);
    }
    await loadItems();
  };

  const handleAdjustQuantity = async (item: InventoryItem, delta: string) => {
    if (!activeHousehold) return;
    setBusyItemId(item.id);
    try {
      const updated = await adjustInventoryQuantity(activeHousehold.id, item.id, delta);
      setData((prev) =>
        prev
          ? { ...prev, items: prev.items.map((entry) => (entry.id === updated.id ? updated : entry)) }
          : prev,
      );
      toast.success(`${updated.name}: ${formatQuantity(updated.quantity)} ${updated.unit}`);
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Could not update quantity."));
    } finally {
      setBusyItemId(null);
    }
  };

  const handleDeleteConfirm = async () => {
    if (!activeHousehold || !deletingItem) return;
    setIsDeleting(true);
    try {
      await deleteInventoryItem(activeHousehold.id, deletingItem.id);
      toast.success(`Removed ${deletingItem.name}.`);
      setDeletingItem(null);
      if (data && data.items.length === 1 && page > 1) {
        setPage(page - 1);
      } else {
        await loadItems();
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to delete item."));
    } finally {
      setIsDeleting(false);
    }
  };

  const clearFilters = () => {
    setSearchInput("");
    setDebouncedSearch("");
    setCategory("");
    setStockFilter("all");
    setSortBy("updated_at");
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
          <h1 className="text-2xl font-bold tracking-tight text-stone-900">Inventory</h1>
        </header>
        <EmptyState
          icon={<HouseholdsIcon className="h-6 w-6" />}
          title="No household selected"
          description="Create or join a household first to manage pantry inventory."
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

  const hasFilters = Boolean(debouncedSearch || category || stockFilter !== "all");
  const items = data?.items ?? [];

  return (
    <div className="space-y-5">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="text-xs font-semibold tracking-wider text-emerald-700 uppercase">
            {activeHousehold.name}
          </p>
          <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-stone-900">Inventory</h1>
        </div>
        <button
          type="button"
          onClick={() => {
            setEditingItem(null);
            setModalOpen(true);
          }}
          className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-800"
        >
          <PlusIcon className="h-4 w-4" />
          Add item
        </button>
      </header>

      {/* Search & Filters */}
      <section
        aria-label="Inventory filters"
        className="space-y-3 rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm"
      >
        <div className="relative">
          <SearchIcon className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-stone-400" />
          <input
            type="search"
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            placeholder="Search pantry items…"
            aria-label="Search pantry items"
            className="h-11 w-full rounded-xl border border-stone-200 bg-stone-50 pr-4 pl-10 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:bg-white focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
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

          <select
            aria-label="Filter by stock status"
            value={stockFilter}
            onChange={(event) => {
              setStockFilter(event.target.value as StockFilter);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
          >
            <option value="all">All stock</option>
            <option value="low">Low &amp; out</option>
            <option value="in_stock">In stock</option>
          </select>

          <select
            aria-label="Sort items by"
            value={sortBy}
            onChange={(event) => {
              setSortBy(event.target.value as InventorySortBy);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
          >
            <option value="updated_at">Sort: Updated</option>
            <option value="name">Sort: Name</option>
            <option value="quantity">Sort: Quantity</option>
            <option value="created_at">Sort: Created</option>
          </select>

          <select
            aria-label="Sort direction"
            value={sortOrder}
            onChange={(event) => {
              setSortOrder(event.target.value as SortOrder);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
          >
            <option value="desc">Descending</option>
            <option value="asc">Ascending</option>
          </select>
        </div>

        {hasFilters && (
          <div className="flex items-center justify-between pt-1 text-xs text-stone-500">
            <span>{data?.total ?? 0} matching items</span>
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

      {error && <ErrorBanner message={error} onRetry={() => void loadItems()} />}

      {isLoading && !data ? (
        <LoadingSpinner label="Loading inventory…" />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<InventoryIcon className="h-6 w-6" />}
          title={hasFilters ? "No matching items" : "Your pantry is empty"}
          description={
            hasFilters
              ? "Try adjusting your search or filter selections."
              : "Add your first grocery item to start keeping track of stock levels."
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
                onClick={() => {
                  setEditingItem(null);
                  setModalOpen(true);
                }}
                className="inline-flex h-11 items-center gap-2 rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white hover:bg-emerald-800"
              >
                <PlusIcon className="h-4 w-4" />
                Add first item
              </button>
            )
          }
        />
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {items.map((item) => {
              const isBusy = busyItemId === item.id;
              const isZero = Number(item.quantity) <= 0;
              return (
                <article
                  key={item.id}
                  className="flex flex-col justify-between rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm transition hover:border-stone-300"
                >
                  <div>
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <h2 className="truncate text-base font-semibold text-stone-900">
                          {item.name}
                        </h2>
                        <p className="mt-0.5 text-xs text-stone-500">
                          {item.category} · Min {formatQuantity(item.minimum_stock)} {item.unit}
                        </p>
                      </div>
                      <StockBadge status={item.stock_status} />
                    </div>
                  </div>

                  <div className="mt-4 flex items-center justify-between gap-2 border-t border-stone-100 pt-3">
                    {/* Quick +/- quantity stepper */}
                    <div className="inline-flex items-center gap-1 rounded-xl border border-stone-200 bg-stone-50 p-1">
                      <button
                        type="button"
                        aria-label={`Decrease quantity of ${item.name}`}
                        disabled={isBusy || isZero}
                        onClick={() => void handleAdjustQuantity(item, "-1")}
                        className="flex h-8 w-8 items-center justify-center rounded-lg bg-white text-stone-700 shadow-xs transition hover:bg-stone-100 disabled:opacity-40"
                      >
                        <MinusIcon className="h-4 w-4" />
                      </button>
                      <span className="min-w-14 px-1.5 text-center text-sm font-semibold tabular-nums text-stone-900">
                        {formatQuantity(item.quantity)}{" "}
                        <span className="text-xs font-medium text-stone-500">{item.unit}</span>
                      </span>
                      <button
                        type="button"
                        aria-label={`Increase quantity of ${item.name}`}
                        disabled={isBusy}
                        onClick={() => void handleAdjustQuantity(item, "1")}
                        className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-700 text-white shadow-xs transition hover:bg-emerald-800 disabled:opacity-40"
                      >
                        <PlusIcon className="h-4 w-4" />
                      </button>
                    </div>

                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        aria-label={`Edit ${item.name}`}
                        onClick={() => {
                          setEditingItem(item);
                          setModalOpen(true);
                        }}
                        className="flex h-9 w-9 items-center justify-center rounded-lg text-stone-500 transition hover:bg-stone-100 hover:text-stone-900"
                      >
                        <EditIcon className="h-4 w-4" />
                      </button>
                      <button
                        type="button"
                        aria-label={`Delete ${item.name}`}
                        onClick={() => setDeletingItem(item)}
                        className="flex h-9 w-9 items-center justify-center rounded-lg text-stone-500 transition hover:bg-rose-50 hover:text-rose-700"
                      >
                        <TrashIcon className="h-4 w-4" />
                      </button>
                    </div>
                  </div>
                  <p className="mt-2 text-[11px] text-stone-400">
                    Updated {formatRelativeTime(item.updated_at)}
                  </p>
                </article>
              );
            })}
          </div>

          {/* Pagination */}
          {data && data.total_pages > 1 && (
            <nav
              aria-label="Pagination"
              className="flex items-center justify-between rounded-2xl border border-stone-200/80 bg-white px-4 py-3 shadow-sm"
            >
              <p className="text-xs text-stone-500 sm:text-sm">
                Page <span className="font-semibold text-stone-900">{data.page}</span> of{" "}
                <span className="font-semibold text-stone-900">{data.total_pages}</span> ({data.total}{" "}
                items)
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
        </>
      )}

      <InventoryItemModal
        open={modalOpen}
        item={editingItem}
        onClose={() => {
          setModalOpen(false);
          setEditingItem(null);
        }}
        onSubmit={handleSaveItem}
      />

      <ConfirmDialog
        open={Boolean(deletingItem)}
        title="Delete pantry item?"
        description={`"${deletingItem?.name ?? ""}" will be permanently removed from ${activeHousehold.name}.`}
        confirmLabel="Delete item"
        isBusy={isDeleting}
        onCancel={() => setDeletingItem(null)}
        onConfirm={() => void handleDeleteConfirm()}
      />
    </div>
  );
}
