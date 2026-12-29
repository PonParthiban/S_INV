import { Modal } from "./Modal";

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  tone?: "danger" | "primary";
  isBusy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  tone = "danger",
  isBusy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const buttonClass =
    tone === "danger"
      ? "bg-rose-600 text-white hover:bg-rose-700 focus-visible:outline-rose-600"
      : "bg-emerald-700 text-white hover:bg-emerald-800 focus-visible:outline-emerald-700";

  return (
    <Modal open={open} title={title} description={description} onClose={onCancel}>
      <div className="mt-2 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <button
          type="button"
          onClick={onCancel}
          disabled={isBusy}
          className="inline-flex h-10 items-center justify-center rounded-xl border border-stone-200 bg-white px-4 text-sm font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50"
        >
          Cancel
        </button>
        <button
          type="button"
          onClick={onConfirm}
          disabled={isBusy}
          className={`inline-flex h-10 items-center justify-center rounded-xl px-4 text-sm font-semibold shadow-sm transition disabled:opacity-50 ${buttonClass}`}
        >
          {isBusy ? "Working…" : confirmLabel}
        </button>
      </div>
    </Modal>
  );
}
