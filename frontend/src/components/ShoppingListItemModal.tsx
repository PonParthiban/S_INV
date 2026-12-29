import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import { getApiErrorMessage } from "../lib/api";
import { formatQuantity } from "../lib/format";
import { CATEGORIES, UNITS } from "../types/api";
import type {
  ItemCategory,
  ItemUnit,
  ShoppingListItem,
  ShoppingListItemPayload,
} from "../types/api";
import { Modal } from "./Modal";

interface ShoppingListItemModalProps {
  open: boolean;
  title?: string;
  description?: string;
  item?: ShoppingListItem | null;
  initialValues?: Partial<ShoppingListItemPayload> | null;
  onClose: () => void;
  onSubmit: (payload: ShoppingListItemPayload) => Promise<void>;
}

const POSITIVE_DECIMAL_RE = /^\d+(\.\d{1,3})?$/;

export function ShoppingListItemModal({
  open,
  title,
  description,
  item = null,
  initialValues = null,
  onClose,
  onSubmit,
}: ShoppingListItemModalProps) {
  const [name, setName] = useState("");
  const [category, setCategory] = useState<ItemCategory>("Grains");
  const [quantity, setQuantity] = useState("1");
  const [unit, setUnit] = useState<ItemUnit>("pcs");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    if (item) {
      setName(item.name);
      setCategory(item.category);
      setQuantity(formatQuantity(item.quantity));
      setUnit(item.unit);
      setNotes(item.notes ?? "");
    } else if (initialValues) {
      setName(initialValues.name ?? "");
      setCategory(initialValues.category ?? "Grains");
      setQuantity(initialValues.quantity ? formatQuantity(initialValues.quantity) : "1");
      setUnit(initialValues.unit ?? "pcs");
      setNotes(initialValues.notes ?? "");
    } else {
      setName("");
      setCategory("Grains");
      setQuantity("1");
      setUnit("pcs");
      setNotes("");
    }
    setError(null);
  }, [open, item, initialValues]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const trimmedName = name.trim();
    const trimmedQty = quantity.trim();
    if (!trimmedName) {
      setError("Item name is required.");
      return;
    }
    if (!POSITIVE_DECIMAL_RE.test(trimmedQty) || Number(trimmedQty) <= 0) {
      setError("Quantity must be greater than 0 (up to 3 decimal places).");
      return;
    }

    setIsSaving(true);
    setError(null);
    try {
      await onSubmit({
        name: trimmedName,
        category,
        quantity: trimmedQty,
        unit,
        notes: notes.trim() ? notes.trim() : null,
      });
      onClose();
    } catch (err) {
      setError(getApiErrorMessage(err, "Unable to save shopping list item."));
    } finally {
      setIsSaving(false);
    }
  };

  const resolvedTitle = title ?? (item ? "Edit shopping item" : "Add to shopping list");
  const resolvedDescription =
    description ??
    (item
      ? "Update quantity, category, or notes for this item."
      : "Review details before adding this item to your household shopping list.");

  return (
    <Modal open={open} title={resolvedTitle} description={resolvedDescription} onClose={onClose}>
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
          <label htmlFor="shop-name" className="mb-1.5 block text-sm font-medium text-stone-700">
            Item name
          </label>
          <input
            id="shop-name"
            type="text"
            required
            maxLength={150}
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="e.g. Whole Milk"
            className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label
              htmlFor="shop-category"
              className="mb-1.5 block text-sm font-medium text-stone-700"
            >
              Category
            </label>
            <select
              id="shop-category"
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
            <label htmlFor="shop-unit" className="mb-1.5 block text-sm font-medium text-stone-700">
              Unit
            </label>
            <select
              id="shop-unit"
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

        <div>
          <label htmlFor="shop-qty" className="mb-1.5 block text-sm font-medium text-stone-700">
            Quantity to buy
          </label>
          <input
            id="shop-qty"
            type="text"
            inputMode="decimal"
            required
            value={quantity}
            onChange={(event) => setQuantity(event.target.value)}
            className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
          />
        </div>

        <div>
          <label htmlFor="shop-notes" className="mb-1.5 block text-sm font-medium text-stone-700">
            Notes <span className="font-normal text-stone-400">(optional)</span>
          </label>
          <textarea
            id="shop-notes"
            rows={2}
            maxLength={500}
            value={notes}
            onChange={(event) => setNotes(event.target.value)}
            placeholder="Preferred brand, pack size, store note…"
            className="w-full rounded-xl border border-stone-200 bg-white px-3.5 py-2.5 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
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
            {isSaving ? "Saving…" : item ? "Save changes" : "Add to list"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
