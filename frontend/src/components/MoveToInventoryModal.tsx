import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import { getApiErrorMessage } from "../lib/api";
import { formatQuantity } from "../lib/format";
import { listInventory } from "../services/inventoryService";
import { CATEGORIES, UNITS } from "../types/api";
import type {
  InventoryItem,
  ItemCategory,
  ItemUnit,
  MoveToInventoryPayload,
  ShoppingListItem,
} from "../types/api";
import { Modal } from "./Modal";

interface MoveToInventoryModalProps {
  open: boolean;
  householdId: string;
  item: ShoppingListItem | null;
  onClose: () => void;
  onSubmit: (payload: MoveToInventoryPayload) => Promise<void>;
}

export function MoveToInventoryModal({
  open,
  householdId,
  item,
  onClose,
  onSubmit,
}: MoveToInventoryModalProps) {
  const [inventoryItems, setInventoryItems] = useState<InventoryItem[]>([]);
  const [loadingInv, setLoadingInv] = useState(false);

  const [action, setAction] = useState<"increase" | "create">("create");
  const [selectedInvId, setSelectedInvId] = useState("");
  const [quantity, setQuantity] = useState("1");
  const [unit, setUnit] = useState<ItemUnit>("pcs");
  const [category, setCategory] = useState<ItemCategory>("Other");
  const [minimumStock, setMinimumStock] = useState("0");
  const [expiryDate, setExpiryDate] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !item) return;
    setError(null);
    setQuantity(formatQuantity(item.quantity));
    setUnit(item.unit);
    setCategory(item.category);
    setMinimumStock("0");
    setExpiryDate("");
    setSelectedInvId("");
    setAction("create");

    let cancelled = false;
    setLoadingInv(true);
    listInventory(householdId, { sort_by: "name", sort_order: "asc", page: 1, page_size: 100 })
      .then((res) => {
        if (cancelled) return;
        setInventoryItems(res.items);
        const match = res.items.find(
          (entry) => entry.name.trim().toLowerCase() === item.name.trim().toLowerCase(),
        );
        if (match) {
          setAction("increase");
          setSelectedInvId(match.id);
        }
      })
      .catch(() => {
        if (!cancelled) setInventoryItems([]);
      })
      .finally(() => {
        if (!cancelled) setLoadingInv(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, householdId, item]);

  const selectedInvItem = inventoryItems.find((entry) => entry.id === selectedInvId) ?? null;
  const unitMismatch =
    action === "increase" && selectedInvItem !== null && selectedInvItem.unit !== unit;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!item) return;
    setError(null);

    const parsedQty = Number(quantity);
    if (!Number.isFinite(parsedQty) || parsedQty <= 0) {
      setError("Quantity must be greater than 0.");
      return;
    }

    if (action === "increase") {
      if (!selectedInvId) {
        setError("Select an existing inventory item to increase.");
        return;
      }
      if (unitMismatch) {
        setError(
          `Unit mismatch: inventory uses "${selectedInvItem?.unit}" while restock specifies "${unit}".`,
        );
        return;
      }
    }

    setIsSaving(true);
    try {
      await onSubmit({
        action,
        inventory_item_id: action === "increase" ? selectedInvId : undefined,
        name: action === "create" ? item.name : undefined,
        category: action === "create" ? category : undefined,
        quantity: quantity.trim(),
        unit,
        minimum_stock: action === "create" ? minimumStock.trim() || "0" : undefined,
        expiry_date: action === "create" && expiryDate ? expiryDate : null,
      });
      onClose();
    } catch (err) {
      setError(getApiErrorMessage(err, "Unable to move item to inventory."));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="Move to Inventory"
      description={
        item
          ? `Add "${item.name}" to your household pantry.`
          : "Restock your pantry from a purchased shopping item."
      }
      onClose={onClose}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="grid grid-cols-2 gap-2 rounded-xl bg-stone-100 p-1">
          <button
            type="button"
            onClick={() => setAction("increase")}
            className={`rounded-lg py-2 text-xs font-semibold transition ${
              action === "increase"
                ? "bg-white text-stone-900 shadow-sm"
                : "text-stone-600 hover:text-stone-900"
            }`}
          >
            Increase existing
          </button>
          <button
            type="button"
            onClick={() => setAction("create")}
            className={`rounded-lg py-2 text-xs font-semibold transition ${
              action === "create"
                ? "bg-white text-stone-900 shadow-sm"
                : "text-stone-600 hover:text-stone-900"
            }`}
          >
            Create new item
          </button>
        </div>

        {action === "increase" && (
          <div>
            <label
              htmlFor="restock-target-item"
              className="mb-1.5 block text-xs font-medium text-stone-700"
            >
              Target inventory item
            </label>
            <select
              id="restock-target-item"
              value={selectedInvId}
              disabled={loadingInv}
              onChange={(event) => {
                const nextId = event.target.value;
                setSelectedInvId(nextId);
              }}
              className="h-10 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:outline-none disabled:opacity-60"
            >
              <option value="">{loadingInv ? "Loading pantry…" : "Select an item…"}</option>
              {inventoryItems.map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {entry.name} ({formatQuantity(entry.quantity)} {entry.unit})
                </option>
              ))}
            </select>
            {unitMismatch && (
              <p role="alert" className="mt-1.5 text-xs font-medium text-amber-800">
                Unit mismatch: inventory uses <strong>{selectedInvItem?.unit}</strong>, restock uses{" "}
                <strong>{unit}</strong>. Adjust the unit below or create a new item.
              </p>
            )}
          </div>
        )}

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label
              htmlFor="restock-qty"
              className="mb-1.5 block text-xs font-medium text-stone-700"
            >
              Quantity to add
            </label>
            <input
              id="restock-qty"
              type="text"
              inputMode="decimal"
              required
              value={quantity}
              onChange={(event) => setQuantity(event.target.value)}
              className="h-10 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:outline-none"
            />
          </div>
          <div>
            <label
              htmlFor="restock-unit"
              className="mb-1.5 block text-xs font-medium text-stone-700"
            >
              Unit
            </label>
            <select
              id="restock-unit"
              value={unit}
              onChange={(event) => setUnit(event.target.value as ItemUnit)}
              className="h-10 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:outline-none"
            >
              {UNITS.map((u) => (
                <option key={u} value={u}>
                  {u}
                </option>
              ))}
            </select>
          </div>
        </div>

        {action === "create" && (
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="restock-category"
                className="mb-1.5 block text-xs font-medium text-stone-700"
              >
                Category
              </label>
              <select
                id="restock-category"
                value={category}
                onChange={(event) => setCategory(event.target.value as ItemCategory)}
                className="h-10 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:outline-none"
              >
                {CATEGORIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label
                htmlFor="restock-min-stock"
                className="mb-1.5 block text-xs font-medium text-stone-700"
              >
                Minimum stock
              </label>
              <input
                id="restock-min-stock"
                type="text"
                inputMode="decimal"
                value={minimumStock}
                onChange={(event) => setMinimumStock(event.target.value)}
                className="h-10 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:outline-none"
              />
            </div>
            <div className="col-span-2">
              <label
                htmlFor="restock-expiry"
                className="mb-1.5 block text-xs font-medium text-stone-700"
              >
                Expiry date (optional)
              </label>
              <input
                id="restock-expiry"
                type="date"
                value={expiryDate}
                onChange={(event) => setExpiryDate(event.target.value)}
                className="h-10 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:outline-none"
              />
            </div>
          </div>
        )}

        {error && (
          <p role="alert" className="rounded-xl bg-rose-50 px-3 py-2 text-xs font-medium text-rose-700">
            {error}
          </p>
        )}

        <div className="flex flex-col-reverse gap-2 pt-1 sm:flex-row sm:justify-end">
          <button
            type="button"
            onClick={onClose}
            disabled={isSaving}
            className="inline-flex h-10 items-center justify-center rounded-xl border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={isSaving || unitMismatch}
            className="inline-flex h-10 items-center justify-center rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
          >
            {isSaving ? "Restocking…" : "Move to Inventory"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
