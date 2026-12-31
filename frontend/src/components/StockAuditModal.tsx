import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import { getApiErrorMessage } from "../lib/api";
import { formatQuantity } from "../lib/format";
import type { InventoryItem, StockAuditPayload, StockAuditReason } from "../types/api";
import { Modal } from "./Modal";

interface StockAuditModalProps {
  open: boolean;
  item: InventoryItem | null;
  onClose: () => void;
  onSubmit: (payload: StockAuditPayload) => Promise<void>;
}

const AUDIT_REASONS: { value: StockAuditReason; label: string; hint: string }[] = [
  {
    value: "MEASUREMENT_CORRECTION",
    label: "Measurement correction",
    hint: "Updates stock only (no consumption record).",
  },
  {
    value: "CONSUMED",
    label: "Consumed",
    hint: "Creates a consumption record for the decrease.",
  },
  {
    value: "SPOILED_EXPIRED",
    label: "Spoiled or expired",
    hint: "Updates stock only (no consumption record).",
  },
  {
    value: "TRANSFERRED",
    label: "Transferred",
    hint: "Updates stock only (no consumption record).",
  },
  {
    value: "UNKNOWN_OTHER",
    label: "Unknown or other",
    hint: "Updates stock only (no consumption record).",
  },
];

export function StockAuditModal({ open, item, onClose, onSubmit }: StockAuditModalProps) {
  const [physicalQty, setPhysicalQty] = useState("");
  const [reason, setReason] = useState<StockAuditReason>("MEASUREMENT_CORRECTION");
  const [notes, setNotes] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !item) return;
    setPhysicalQty(formatQuantity(item.quantity));
    setReason("MEASUREMENT_CORRECTION");
    setNotes("");
    setError(null);
  }, [open, item]);

  const recordedNum = item ? Number(item.quantity) : 0;
  const physicalNum = physicalQty.trim() === "" ? NaN : Number(physicalQty);
  const hasValidQty = Number.isFinite(physicalNum) && physicalNum >= 0;
  const diff = hasValidQty ? physicalNum - recordedNum : null;
  const invalidConsumed = reason === "CONSUMED" && diff !== null && diff >= 0;

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!item) return;
    setError(null);
    if (!hasValidQty) {
      setError("Enter a valid physical count (0 or greater).");
      return;
    }
    if (invalidConsumed) {
      setError("Reason 'Consumed' requires the counted quantity to be less than recorded stock.");
      return;
    }

    setIsSaving(true);
    try {
      await onSubmit({
        physical_quantity: physicalQty.trim(),
        reason,
        notes: notes.trim() || null,
      });
      onClose();
    } catch (err) {
      setError(getApiErrorMessage(err, "Unable to save stock audit."));
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      title="Physical stock audit"
      description={
        item
          ? `Compare recorded stock with your actual count for "${item.name}".`
          : "Reconcile recorded stock against a physical count."
      }
      onClose={onClose}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="grid grid-cols-2 gap-3 rounded-xl bg-stone-50 p-3 text-xs">
          <div>
            <p className="text-stone-500">Recorded quantity</p>
            <p className="mt-0.5 text-base font-bold tabular-nums text-stone-900">
              {item ? `${formatQuantity(item.quantity)} ${item.unit}` : "—"}
            </p>
          </div>
          <div>
            <p className="text-stone-500">Difference</p>
            <p
              className={`mt-0.5 text-base font-bold tabular-nums ${
                diff === null || diff === 0
                  ? "text-stone-600"
                  : diff < 0
                    ? "text-amber-700"
                    : "text-emerald-700"
              }`}
            >
              {diff === null ? "—" : `${diff > 0 ? "+" : ""}${Number(diff.toFixed(3))} ${item?.unit ?? ""}`}
            </p>
          </div>
        </div>

        <div>
          <label htmlFor="audit-physical-qty" className="mb-1.5 block text-xs font-medium text-stone-700">
            Physically counted quantity ({item?.unit})
          </label>
          <input
            id="audit-physical-qty"
            type="text"
            inputMode="decimal"
            required
            value={physicalQty}
            onChange={(event) => setPhysicalQty(event.target.value)}
            className="h-10 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:outline-none"
          />
        </div>

        <div>
          <label htmlFor="audit-reason" className="mb-1.5 block text-xs font-medium text-stone-700">
            Reason for difference
          </label>
          <select
            id="audit-reason"
            value={reason}
            onChange={(event) => setReason(event.target.value as StockAuditReason)}
            className="h-10 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 focus:border-emerald-600 focus:outline-none"
          >
            {AUDIT_REASONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          <p className="mt-1 text-[11px] text-stone-500">
            {AUDIT_REASONS.find((r) => r.value === reason)?.hint}
          </p>
        </div>

        <div>
          <label htmlFor="audit-notes" className="mb-1.5 block text-xs font-medium text-stone-700">
            Notes (optional)
          </label>
          <input
            id="audit-notes"
            type="text"
            maxLength={500}
            value={notes}
            onChange={(event) => setNotes(event.target.value)}
            placeholder="e.g. Shelf count before weekend shopping"
            className="h-10 w-full rounded-xl border border-stone-200 bg-white px-3 text-sm text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:outline-none"
          />
        </div>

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
            disabled={isSaving || !hasValidQty || invalidConsumed}
            className="inline-flex h-10 items-center justify-center rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
          >
            {isSaving ? "Saving…" : "Confirm audit"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
