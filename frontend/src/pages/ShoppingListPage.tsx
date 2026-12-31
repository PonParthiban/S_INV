import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState, ErrorBanner, LoadingSpinner } from "../components/EmptyState";
import {
  EditIcon,
  HouseholdsIcon,
  InventoryIcon,
  PlusIcon,
  SearchIcon,
  ShoppingCartIcon,
  TrashIcon,
} from "../components/Icons";
import { MoveToInventoryModal } from "../components/MoveToInventoryModal";
import { ShoppingListItemModal } from "../components/ShoppingListItemModal";
import { useHouseholds } from "../context/HouseholdContext";
import { useToast } from "../context/ToastContext";
import { getApiErrorMessage } from "../lib/api";
import { formatQuantity, formatRelativeTime } from "../lib/format";
import {
  createShoppingListItem,
  deleteShoppingListItem,
  getShoppingListSummary,
  listShoppingList,
  moveShoppingItemToInventory,
  updateShoppingListItem,
} from "../services/shoppingListService";
import { CATEGORIES } from "../types/api";
import type {
  ItemCategory,
  MoveToInventoryPayload,
  ShoppingListItem,
  ShoppingListItemPayload,
  ShoppingListResponse,
  ShoppingListSortBy,
  ShoppingListSummary,
  SortOrder,
} from "../types/api";

type PurchaseFilter = "all" | "pending" | "purchased";

export function ShoppingListPage() {
  const { activeHousehold, isLoading: householdLoading } = useHouseholds();
  const toast = useToast();

  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [category, setCategory] = useState<ItemCategory | "">("");
  const [purchaseFilter, setPurchaseFilter] = useState<PurchaseFilter>("all");
  const [sortBy, setSortBy] = useState<ShoppingListSortBy>("created_at");
  const [sortOrder, setSortOrder] = useState<SortOrder>("desc");
  const [page, setPage] = useState(1);
  const pageSize = 20;

  const [data, setData] = useState<ShoppingListResponse | null>(null);
  const [summary, setSummary] = useState<ShoppingListSummary | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyItemId, setBusyItemId] = useState<string | null>(null);

  const [modalOpen, setModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<ShoppingListItem | null>(null);
  const [deletingItem, setDeletingItem] = useState<ShoppingListItem | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [restockingItem, setRestockingItem] = useState<ShoppingListItem | null>(null);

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

  const loadShoppingList = useCallback(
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
          listShoppingList(
            activeHousehold.id,
            {
              search: debouncedSearch,
              category,
              is_purchased: purchaseFilter === "all" ? null : purchaseFilter === "purchased",
              sort_by: sortBy,
              sort_order: sortOrder,
              page,
              page_size: pageSize,
            },
            signal,
          ),
          getShoppingListSummary(activeHousehold.id, signal),
        ]);
        setData(listData);
        setSummary(summaryData);
      } catch (err) {
        if (signal?.aborted) return;
        setError(getApiErrorMessage(err, "Unable to load shopping list."));
      } finally {
        if (!signal?.aborted) setIsLoading(false);
      }
    },
    [activeHousehold, debouncedSearch, category, purchaseFilter, sortBy, sortOrder, page],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadShoppingList(controller.signal);
    return () => controller.abort();
  }, [loadShoppingList]);

  const handleSaveItem = async (payload: ShoppingListItemPayload) => {
    if (!activeHousehold) return;
    if (editingItem) {
      await updateShoppingListItem(activeHousehold.id, editingItem.id, payload);
      toast.success(`Updated ${payload.name}.`);
    } else {
      await createShoppingListItem(activeHousehold.id, payload);
      toast.success(`Added ${payload.name} to shopping list.`);
      setPage(1);
    }
    await loadShoppingList();
  };

  const handleTogglePurchased = async (item: ShoppingListItem) => {
    if (!activeHousehold) return;
    setBusyItemId(item.id);
    try {
      const updated = await updateShoppingListItem(activeHousehold.id, item.id, {
        is_purchased: !item.is_purchased,
      });
      toast.success(
        updated.is_purchased
          ? `Marked ${updated.name} as purchased.`
          : `Moved ${updated.name} back to pending.`,
      );
      await loadShoppingList();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Could not update item status."));
    } finally {
      setBusyItemId(null);
    }
  };

  const handleMoveToInventory = async (payload: MoveToInventoryPayload) => {
    if (!activeHousehold || !restockingItem) return;
    const res = await moveShoppingItemToInventory(activeHousehold.id, restockingItem.id, payload);
    toast.success(
      res.action === "increase"
        ? `Restocked ${res.inventory_item.name} to ${formatQuantity(res.inventory_item.quantity)} ${res.inventory_item.unit}.`
        : `Added ${res.inventory_item.name} (${formatQuantity(res.inventory_item.quantity)} ${res.inventory_item.unit}) to inventory.`,
    );
    await loadShoppingList();
  };

  const handleDeleteConfirm = async () => {
    if (!activeHousehold || !deletingItem) return;
    setIsDeleting(true);
    try {
      await deleteShoppingListItem(activeHousehold.id, deletingItem.id);
      toast.success(`Removed ${deletingItem.name}.`);
      setDeletingItem(null);
      if (data && data.items.length === 1 && page > 1) {
        setPage(page - 1);
      } else {
        await loadShoppingList();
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
    setPurchaseFilter("all");
    setSortBy("created_at");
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
          <h1 className="text-2xl font-bold tracking-tight text-stone-900">Shopping List</h1>
        </header>
        <EmptyState
          icon={<HouseholdsIcon className="h-6 w-6" />}
          title="No household selected"
          description="Create or join a household first to manage your shared shopping list."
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
  const pendingItems = items.filter((item) => !item.is_purchased);
  const purchasedItems = items.filter((item) => item.is_purchased);
  const hasFilters = Boolean(debouncedSearch || category || purchaseFilter !== "all");

  const renderItemRow = (item: ShoppingListItem) => {
    const isBusy = busyItemId === item.id;
    return (
      <li
        key={item.id}
        className={`flex items-start justify-between gap-3 rounded-2xl border p-4 transition ${
          item.is_purchased
            ? "border-stone-200/60 bg-stone-50/70"
            : "border-stone-200/80 bg-white shadow-sm"
        }`}
      >
        <div className="flex min-w-0 items-start gap-3">
          <input
            type="checkbox"
            checked={item.is_purchased}
            disabled={isBusy}
            onChange={() => void handleTogglePurchased(item)}
            aria-label={`Mark ${item.name} as ${item.is_purchased ? "pending" : "purchased"}`}
            className="mt-0.5 h-5 w-5 shrink-0 cursor-pointer rounded border-stone-300 text-emerald-700 accent-emerald-700 disabled:opacity-50"
          />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <p
                className={`truncate text-sm font-semibold ${
                  item.is_purchased ? "text-stone-500 line-through" : "text-stone-900"
                }`}
              >
                {item.name}
              </p>
              <span className="inline-flex items-center rounded-full bg-stone-100 px-2 py-0.5 text-[11px] font-medium text-stone-600 ring-1 ring-stone-200/80 ring-inset">
                {item.category}
              </span>
              {item.restocked_at && (
                <span className="inline-flex items-center rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 ring-1 ring-emerald-200 ring-inset">
                  Restocked
                </span>
              )}
            </div>
            <p className="mt-1 text-xs font-medium text-stone-600 tabular-nums">
              {formatQuantity(item.quantity)} {item.unit}
              {item.purchased_at && (
                <span className="ml-2 font-normal text-stone-400">
                  · Purchased {formatRelativeTime(item.purchased_at)}
                </span>
              )}
            </p>
            {item.notes && <p className="mt-1 text-xs text-stone-500">{item.notes}</p>}
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {item.is_purchased && !item.restocked_at && (
            <button
              type="button"
              onClick={() => setRestockingItem(item)}
              className="mr-1 inline-flex h-8 items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 text-xs font-semibold text-emerald-800 transition hover:bg-emerald-100"
            >
              <InventoryIcon className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Move to Inventory</span>
              <span className="sm:hidden">Restock</span>
            </button>
          )}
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
      </li>
    );
  };

  return (
    <div className="space-y-5">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="text-xs font-semibold tracking-wider text-emerald-700 uppercase">
            {activeHousehold.name}
          </p>
          <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-stone-900">Shopping List</h1>
          <p className="mt-0.5 text-xs text-stone-500">
            Checking off an item does not modify pantry inventory quantities.
          </p>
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

      {/* Summary Strip */}
      {summary && (
        <section aria-label="Shopping list summary" className="grid grid-cols-3 gap-3">
          <div className="rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm">
            <p className="text-xs font-medium text-stone-500">Total</p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-stone-900">
              {summary.total_items}
            </p>
          </div>
          <div className="rounded-2xl border border-amber-200/80 bg-amber-50/50 p-4 shadow-sm">
            <p className="text-xs font-medium text-amber-800">Pending</p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-amber-700">
              {summary.pending_count}
            </p>
          </div>
          <div className="rounded-2xl border border-emerald-200/70 bg-emerald-50/40 p-4 shadow-sm">
            <p className="text-xs font-medium text-emerald-800">Purchased</p>
            <p className="mt-1 text-2xl font-bold tabular-nums text-emerald-700">
              {summary.purchased_count}
            </p>
          </div>
        </section>
      )}

      {/* Search & Filters */}
      <section
        aria-label="Shopping list filters"
        className="space-y-3 rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm"
      >
        <div className="relative">
          <SearchIcon className="pointer-events-none absolute top-1/2 left-3.5 h-4 w-4 -translate-y-1/2 text-stone-400" />
          <input
            type="search"
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            placeholder="Search shopping list…"
            aria-label="Search shopping list"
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
            aria-label="Filter by purchase status"
            value={purchaseFilter}
            onChange={(event) => {
              setPurchaseFilter(event.target.value as PurchaseFilter);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
          >
            <option value="all">All items</option>
            <option value="pending">Pending</option>
            <option value="purchased">Purchased</option>
          </select>

          <select
            aria-label="Sort items by"
            value={sortBy}
            onChange={(event) => {
              setSortBy(event.target.value as ShoppingListSortBy);
              setPage(1);
            }}
            className="h-10 rounded-xl border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 focus:border-emerald-600 focus:outline-none sm:text-sm"
          >
            <option value="created_at">Sort: Created</option>
            <option value="name">Sort: Name</option>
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

      {error && <ErrorBanner message={error} onRetry={() => void loadShoppingList()} />}

      {isLoading && !data ? (
        <LoadingSpinner label="Loading shopping list…" />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<ShoppingCartIcon className="h-6 w-6" />}
          title={hasFilters ? "No matching items" : "Your shopping list is empty"}
          description={
            hasFilters
              ? "Try adjusting your search or filter selections."
              : "Add groceries manually or send low-stock items straight from Inventory."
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
              <div className="flex flex-wrap justify-center gap-2">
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
                <Link
                  to="/inventory"
                  className="inline-flex h-11 items-center rounded-xl border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50"
                >
                  Browse inventory
                </Link>
              </div>
            )
          }
        />
      ) : (
        <div className="space-y-6">
          {pendingItems.length > 0 && (
            <section aria-label="Pending items" className="space-y-2.5">
              <h2 className="px-1 text-xs font-semibold tracking-wider text-stone-400 uppercase">
                Pending ({pendingItems.length})
              </h2>
              <ul className="space-y-2.5">{pendingItems.map(renderItemRow)}</ul>
            </section>
          )}

          {purchasedItems.length > 0 && (
            <section aria-label="Purchased items" className="space-y-2.5">
              <h2 className="px-1 text-xs font-semibold tracking-wider text-stone-400 uppercase">
                Purchased ({purchasedItems.length})
              </h2>
              <ul className="space-y-2.5">{purchasedItems.map(renderItemRow)}</ul>
            </section>
          )}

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
        </div>
      )}

      <ShoppingListItemModal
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
        title="Delete shopping item?"
        description={`"${deletingItem?.name ?? ""}" will be removed from ${activeHousehold.name}'s shopping list.`}
        confirmLabel="Delete item"
        isBusy={isDeleting}
        onCancel={() => setDeletingItem(null)}
        onConfirm={() => void handleDeleteConfirm()}
      />

      <MoveToInventoryModal
        open={Boolean(restockingItem)}
        householdId={activeHousehold.id}
        item={restockingItem}
        onClose={() => setRestockingItem(null)}
        onSubmit={handleMoveToInventory}
      />
    </div>
  );
}
