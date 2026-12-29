import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import { getApiErrorMessage } from "../lib/api";
import { formatQuantity } from "../lib/format";
import { CATEGORIES, UNITS } from "../types/api";
import type {
  InventoryItem,
  InventoryItemPayload,
  ItemCategory,
  ItemUnit,
} from "../types/api";
import { Modal } from "./Modal";

interface InventoryItemModalProps {
  open: boolean;
  item: InventoryItem | null;
  onClose: () => void;
  onSubmit: (payload: InventoryItemPayload) => Promise<void>;
}

const DECIMAL_RE = /^\d+(\.\d{1,3})?$/;

export function InventoryItemModal({
  open,
  item,
  onClose,
  onSubmit,
}: InventoryItemModalProps) {
  const [name, setName] = useState("");
  const [category, setCategory] = useState<ItemCategory>("Grains");
  const [quantity, setQuantity] = useState("1");
  const [unit, setUnit] = useState<ItemUnit>("pcs");
  const [minimumStock, setMinimumStock] = useState("0");
  const [expiryDate, setExpiryDate] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    if (item) {
      setName(item.name);
      setCategory(item.category);
      setQuantity(formatQuantity(item.quantity));
      setUnit(item.unit);
      setMinimumStock(formatQuantity(item.minimum_stock));
      setExpiryDate(item.expiry_date ?? "");
    } else {
      setName("");
      setCategory("Grains");
      setQuantity("1");
      setUnit("pcs");
      setMinimumStock("0");
      setExpiryDate("");
    }
    setError(null);
  }, [open, item]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmedName = name.trim();
    if (!trimmedName) {
      setError("Item name is required.");
      return;
    }
    if (!DECIMAL_RE.test(quantity.trim())) {
      setError("Quantity must be zero or a positive number (up to 3 decimal places).");
      return;
    }
    if (!DECIMAL_RE.test(minimumStock.trim())) {
      setError("Minimum stock must be zero or a positive number (up to 3 decimal places).");
      return;
    }

    setIsSaving(true);
    setError(null);
    try {
      await onSubmit({
        name: trimmedName,
        category,
        quantity: quantity.trim(),
        unit,
        minimum_stock: minimumStock.trim(),
        expiry_date: expiryDate.trim() ? expiryDate.trim() : null,
      });
      onClose();
    } catch (err) {
      setError(getApiErrorMessage(err, "Unable to save inventory item."));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title={item ? "Edit pantry item" : "Add pantry item"}
      description={
        item
          ? "Update the details, quantity, or restock threshold."
          : "Track a new grocery item in this household pantry."
      }
      onClose={onClose}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && (
          <div
            role="alert"
            className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700"
          >
            {error}
          </div>
        )}

        <div>
          <label htmlFor="item-name" className="mb-1.5 block text-sm font-medium text-stone-700">
            Item name
          </label>
          <input
            id="item-name"
            type="text"
            required
            maxLength={150}
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="e.g. Basmati Rice"
            className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label htmlFor="item-category" className="mb-1.5 block text-sm font-medium text-stone-700">
              Category
            </label>
            <select
              id="item-category"
              value={category}
              onChange={(event) => setCategory(event.target.value as ItemCategory)}
              className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
            >
              {CATEGORIES.map((cat) => (
                <option key={cat} value={cat}>
                  {cat}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="item-unit" className="mb-1.5 block text-sm font-medium text-stone-700">
              Unit
            </label>
            <select
              id="item-unit"
              value={unit}
              onChange={(event) => setUnit(event.target.value as ItemUnit)}
              className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
            >
              {UNITS.map((u) => (
                <option key={u} value={u}>
                  {u}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label htmlFor="item-quantity" className="mb-1.5 block text-sm font-medium text-stone-700">
              Quantity
            </label>
            <input
              id="item-quantity"
              type="text"
              inputMode="decimal"
              required
              value={quantity}
              onChange={(event) => setQuantity(event.target.value)}
              className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="item-min-stock" className="mb-1.5 block text-sm font-medium text-stone-700">
              Minimum stock
            </label>
            <input
              id="item-min-stock"
              type="text"
              inputMode="decimal"
              required
              value={minimumStock}
              onChange={(event) => setMinimumStock(event.target.value)}
              className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
            />
          </div>
        </div>

        <div>
          <div className="mb-1.5 flex items-center justify-between">
            <label htmlFor="item-expiry-date" className="text-sm font-medium text-stone-700">
              Expiry date <span className="font-normal text-stone-400">(optional)</span>
            </label>
            {expiryDate && (
              <button
                type="button"
                onClick={() => setExpiryDate("")}
                className="text-xs font-medium text-stone-500 hover:text-stone-800"
              >
                Clear
              </button>
            )}
          </div>
          <input
            id="item-expiry-date"
            type="date"
            value={expiryDate}
            onChange={(event) => setExpiryDate(event.target.value)}
            className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
          />
        </div>

        <div className="flex flex-col-reverse gap-2 pt-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            onClick={onClose}
            disabled={isSaving}
            className="inline-flex h-11 items-center justify-center rounded-xl border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={isSaving}
            className="inline-flex h-11 items-center justify-center rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-800 disabled:opacity-50"
          >
            {isSaving ? "Saving…" : item ? "Save changes" : "Add item"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
