import { useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";

import { getApiErrorMessage } from "../lib/api";
import { formatQuantity } from "../lib/format";
import { listInventory } from "../services/inventoryService";
import type { ConsumptionCreatePayload, InventoryItem } from "../types/api";
import { LoadingSpinner } from "./EmptyState";
import { Modal } from "./Modal";

interface RecordConsumptionModalProps {
  open: boolean;
  householdId: string;
  onClose: () => void;
  onSubmit: (payload: ConsumptionCreatePayload) => Promise<void>;
}

const POSITIVE_DECIMAL_RE = /^\d+(\.\d{1,3})?$/;

function todayIsoDate(): string {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function RecordConsumptionModal({
  open,
  householdId,
  onClose,
  onSubmit,
}: RecordConsumptionModalProps) {
  const [items, setItems] = useState<InventoryItem[]>([]);
  const [loadingItems, setLoadingItems] = useState(false);
  const [selectedItemId, setSelectedItemId] = useState("");
  const [quantity, setQuantity] = useState("1");
  const [consumedDate, setConsumedDate] = useState(todayIsoDate);
  const [notes, setNotes] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setError(null);
    setQuantity("1");
    setConsumedDate(todayIsoDate());
    setNotes("");
    setLoadingItems(true);

    const controller = new AbortController();
    listInventory(
      householdId,
      { sort_by: "name", sort_order: "asc", page: 1, page_size: 100 },
      controller.signal,
    )
      .then((res) => {
        const available = res.items.filter((entry) => Number(entry.quantity) > 0);
        setItems(available);
        setSelectedItemId(available[0]?.id ?? "");
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setError(getApiErrorMessage(err, "Unable to load inventory items."));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingItems(false);
      });

    return () => controller.abort();
  }, [open, householdId]);

  const selectedItem = useMemo(
    () => items.find((entry) => entry.id === selectedItemId) ?? null,
    [items, selectedItemId],
  );

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!selectedItem) {
      setError("Please select an inventory item.");
      return;
    }
    const trimmedQty = quantity.trim();
    if (!POSITIVE_DECIMAL_RE.test(trimmedQty) || Number(trimmedQty) <= 0) {
      setError("Quantity consumed must be greater than 0 (up to 3 decimal places).");
      return;
    }
    if (Number(trimmedQty) > Number(selectedItem.quantity)) {
      setError(
        `Cannot consume more than available stock (${formatQuantity(selectedItem.quantity)} ${selectedItem.unit}).`,
      );
      return;
    }

    setIsSaving(true);
    setError(null);
    try {
      const consumedAtIso = consumedDate ? `${consumedDate}T12:00:00Z` : undefined;
      await onSubmit({
        inventory_item_id: selectedItem.id,
        quantity_consumed: trimmedQty,
        consumed_at: consumedAtIso,
        notes: notes.trim() ? notes.trim() : null,
      });
      onClose();
    } catch (err) {
      setError(getApiErrorMessage(err, "Unable to record consumption."));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="Record consumption"
      description="Logging usage will atomically subtract this amount from pantry stock."
      onClose={onClose}
    >
      {loadingItems ? (
        <LoadingSpinner label="Loading available pantry items…" />
      ) : items.length === 0 ? (
        <div className="space-y-4">
          <p className="text-sm text-stone-600">
            No pantry items currently have stock available to consume. Add or restock items in
            Inventory first.
          </p>
          <div className="flex justify-end">
            <button
              type="button"
              onClick={onClose}
              className="inline-flex h-10 items-center justify-center rounded-xl border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50"
            >
              Close
            </button>
          </div>
        </div>
      ) : (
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
            <label
              htmlFor="consume-item"
              className="mb-1.5 block text-sm font-medium text-stone-700"
            >
              Inventory item
            </label>
            <select
              id="consume-item"
              value={selectedItemId}
              onChange={(event) => setSelectedItemId(event.target.value)}
              className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
            >
              {items.map((entry) => (
                <option key={entry.id} value={entry.id}>
                  {entry.name} ({formatQuantity(entry.quantity)} {entry.unit} available)
                </option>
              ))}
            </select>
            {selectedItem && (
              <p className="mt-1.5 text-xs text-stone-500">
                Current stock:{" "}
                <span className="font-semibold tabular-nums text-stone-800">
                  {formatQuantity(selectedItem.quantity)} {selectedItem.unit}
                </span>{" "}
                · {selectedItem.category}
              </p>
            )}
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="consume-qty"
                className="mb-1.5 block text-sm font-medium text-stone-700"
              >
                Quantity used {selectedItem ? `(${selectedItem.unit})` : ""}
              </label>
              <input
                id="consume-qty"
                type="text"
                inputMode="decimal"
                required
                value={quantity}
                onChange={(event) => setQuantity(event.target.value)}
                className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
              />
            </div>

            <div>
              <label
                htmlFor="consume-date"
                className="mb-1.5 block text-sm font-medium text-stone-700"
              >
                Date
              </label>
              <input
                id="consume-date"
                type="date"
                required
                value={consumedDate}
                onChange={(event) => setConsumedDate(event.target.value)}
                className="h-11 w-full rounded-xl border border-stone-200 bg-white px-3.5 text-sm text-stone-900 focus:border-emerald-600 focus:ring-2 focus:ring-emerald-600/20 focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="consume-notes"
              className="mb-1.5 block text-sm font-medium text-stone-700"
            >
              Notes <span className="font-normal text-stone-400">(optional)</span>
            </label>
            <textarea
              id="consume-notes"
              rows={2}
              maxLength={500}
              value={notes}
              onChange={(event) => setNotes(event.target.value)}
              placeholder="e.g. Dinner prep, baking, breakfast…"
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
              {isSaving ? "Recording…" : "Record usage"}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}
