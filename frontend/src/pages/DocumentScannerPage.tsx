import { useCallback, useEffect, useRef, useState } from "react";
import type { DragEvent } from "react";
import { Link } from "react-router-dom";

import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState, ErrorBanner, LoadingSpinner } from "../components/EmptyState";
import { HouseholdsIcon, InventoryIcon, PlusIcon, ScanIcon, ShoppingCartIcon, TrashIcon } from "../components/Icons";
import { useHouseholds } from "../context/HouseholdContext";
import { useToast } from "../context/ToastContext";
import { getApiErrorMessage } from "../lib/api";
import { formatRelativeTime } from "../lib/format";
import {
  confirmDocumentImport,
  deleteDocumentImport,
  listDocumentImports,
  processDocumentImport,
  updateDocumentClassification,
  uploadDocument,
} from "../services/documentImportService";
import { listInventory } from "../services/inventoryService";
import { CATEGORIES, UNITS } from "../types/api";
import type {
  DocumentImport,
  DocumentProcessingStatus,
  DocumentType,
  ImportDestination,
  InventoryItem,
  ItemCategory,
  ItemUnit,
  ReceiptConfirmAction,
} from "../types/api";

interface EditableRow {
  localId: string;
  name: string;
  category: ItemCategory;
  quantity: string;
  unit: ItemUnit | "";
  unit_price: string;
  line_total: string;
  notes: string;
  action: ReceiptConfirmAction;
  existing_inventory_item_id: string;
  needs_review: boolean;
  review_reasons: string[];
  confidence: number | null;
}

const STATUS_STYLES: Record<DocumentProcessingStatus, string> = {
  PENDING: "bg-stone-100 text-stone-700 ring-stone-200",
  PROCESSING: "bg-sky-50 text-sky-700 ring-sky-200",
  COMPLETED: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  FAILED: "bg-rose-50 text-rose-700 ring-rose-200",
};

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function makeLocalId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function buildEditableRows(doc: DocumentImport): EditableRow[] {
  const extracted = doc.extracted_data?.items ?? [];
  return extracted.map((item) => ({
    localId: makeLocalId(),
    name: item.name,
    category: item.category ?? "Other",
    quantity: item.quantity ?? "",
    unit: item.unit ?? "",
    unit_price: item.unit_price ?? "",
    line_total: item.line_total ?? "",
    notes: item.notes ?? "",
    action: "create",
    existing_inventory_item_id: "",
    needs_review: item.needs_review,
    review_reasons: item.review_reasons ?? [],
    confidence: item.confidence,
  }));
}

export function DocumentScannerPage() {
  const { activeHousehold, isLoading: householdLoading } = useHouseholds();
  const toast = useToast();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [imports, setImports] = useState<DocumentImport[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [inventoryItems, setInventoryItems] = useState<InventoryItem[]>([]);
  const [loadingList, setLoadingList] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [isProcessing, setIsProcessing] = useState(false);
  const [isConfirming, setIsConfirming] = useState(false);
  const [deletingDoc, setDeletingDoc] = useState<DocumentImport | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const [storeName, setStoreName] = useState("");
  const [purchaseDate, setPurchaseDate] = useState("");
  const [rows, setRows] = useState<EditableRow[]>([]);
  const [destination, setDestination] = useState<ImportDestination | "">("");

  const selectedDoc = imports.find((entry) => entry.id === selectedId) ?? null;

  const syncReviewState = useCallback((doc: DocumentImport | null) => {
    setDestination("");
    if (!doc) {
      setStoreName("");
      setPurchaseDate("");
      setRows([]);
      return;
    }
    setStoreName(doc.extracted_data?.store_name ?? "");
    setPurchaseDate(doc.extracted_data?.purchase_date ?? "");
    setRows(buildEditableRows(doc));
  }, []);

  const loadImports = useCallback(
    async (preferredId?: string, signal?: AbortSignal) => {
      if (!activeHousehold) {
        setImports([]);
        setSelectedId(null);
        return;
      }
      setLoadingList(true);
      setError(null);
      try {
        const [docRes, invRes] = await Promise.all([
          listDocumentImports(activeHousehold.id, 1, 20, signal),
          listInventory(activeHousehold.id, { sort_by: "name", sort_order: "asc", page: 1, page_size: 100 }, signal),
        ]);
        setImports(docRes.items);
        setInventoryItems(invRes.items);
        const nextId =
          preferredId && docRes.items.some((d) => d.id === preferredId)
            ? preferredId
            : selectedId && docRes.items.some((d) => d.id === selectedId)
              ? selectedId
              : (docRes.items[0]?.id ?? null);
        setSelectedId(nextId);
        const nextDoc = docRes.items.find((d) => d.id === nextId) ?? null;
        syncReviewState(nextDoc);
      } catch (err) {
        if (signal?.aborted) return;
        setError(getApiErrorMessage(err, "Unable to load document imports."));
      } finally {
        if (!signal?.aborted) setLoadingList(false);
      }
    },
    [activeHousehold, selectedId, syncReviewState],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadImports(undefined, controller.signal);
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeHousehold?.id]);

  const handleSelectDoc = (doc: DocumentImport) => {
    setSelectedId(doc.id);
    syncReviewState(doc);
  };

  const handleFileUpload = async (file: File) => {
    if (!activeHousehold) return;
    setIsUploading(true);
    setError(null);
    try {
      const uploaded = await uploadDocument(activeHousehold.id, file);
      toast.success(`Uploaded "${uploaded.original_filename}".`);
      setImports((prev) => [uploaded, ...prev]);
      setSelectedId(uploaded.id);
      syncReviewState(uploaded);
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Upload failed."));
    } finally {
      setIsUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setIsDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (file) void handleFileUpload(file);
  };

  const handleProcess = async (doc: DocumentImport) => {
    if (!activeHousehold) return;
    setIsProcessing(true);
    try {
      const processed = await processDocumentImport(activeHousehold.id, doc.id);
      setImports((prev) => prev.map((entry) => (entry.id === processed.id ? processed : entry)));
      setSelectedId(processed.id);
      syncReviewState(processed);
      if (processed.processing_status === "COMPLETED") {
        toast.success(`Processed as ${processed.document_type.replace("_", " ")}.`);
      } else if (processed.processing_status === "FAILED") {
        toast.error(processed.error_message || "Document processing failed.");
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to process document."));
    } finally {
      setIsProcessing(false);
    }
  };

  const handleClassificationChange = async (doc: DocumentImport, nextType: DocumentType) => {
    if (!activeHousehold) return;
    try {
      const updated = await updateDocumentClassification(activeHousehold.id, doc.id, nextType, true);
      setImports((prev) => prev.map((entry) => (entry.id === updated.id ? updated : entry)));
      syncReviewState(updated);
      toast.success(`Classification updated to ${nextType.replace("_", " ")}.`);
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to update classification."));
    }
  };

  const updateRow = (localId: string, patch: Partial<EditableRow>) => {
    setRows((prev) => prev.map((row) => (row.localId === localId ? { ...row, ...patch } : row)));
  };

  const addEmptyRow = () => {
    setRows((prev) => [
      ...prev,
      {
        localId: makeLocalId(),
        name: "",
        category: "Other",
        quantity: "1",
        unit: "pcs",
        unit_price: "",
        line_total: "",
        notes: "",
        action: "create",
        existing_inventory_item_id: "",
        needs_review: false,
        review_reasons: [],
        confidence: null,
      },
    ]);
  };

  const removeRow = (localId: string) => {
    setRows((prev) => prev.filter((row) => row.localId !== localId));
  };

  const handleConfirm = async () => {
    if (!activeHousehold || !selectedDoc) return;
    if (!destination) {
      toast.error("Please choose where to add these items (Inventory or Shopping List).");
      return;
    }
    const activeRows = rows.filter((row) => row.action !== "skip");
    if (activeRows.length === 0) {
      toast.error("Add or keep at least one item before confirming.");
      return;
    }

    for (const row of activeRows) {
      if (!row.name.trim()) {
        toast.error("Every item must have a name.");
        return;
      }
      const qtyNum = Number(row.quantity);
      if (!row.quantity.trim() || !Number.isFinite(qtyNum) || qtyNum <= 0) {
        toast.error(`Enter a positive quantity for "${row.name}".`);
        return;
      }
      if (!row.unit) {
        toast.error(`Select a unit for "${row.name}".`);
        return;
      }
      if (destination === "INVENTORY" && row.action === "increase") {
        if (!row.existing_inventory_item_id) {
          toast.error(`Select an existing inventory item to increase for "${row.name}".`);
          return;
        }
        const matched = inventoryItems.find((i) => i.id === row.existing_inventory_item_id);
        if (matched && matched.unit !== row.unit) {
          toast.error(
            `Unit mismatch for "${matched.name}": inventory uses ${matched.unit}, item has ${row.unit}.`,
          );
          return;
        }
      }
    }

    setIsConfirming(true);
    try {
      const payload =
        destination === "INVENTORY"
          ? {
              destination,
              store_name: storeName.trim() || null,
              purchase_date: purchaseDate.trim() || null,
              receipt_items: rows.map((row) => ({
                action: row.action,
                existing_inventory_item_id:
                  row.action === "increase" ? row.existing_inventory_item_id || null : null,
                name: row.name.trim(),
                category: row.category,
                quantity: row.quantity.trim(),
                unit: row.unit as ItemUnit,
                minimum_stock: "0",
                unit_price: row.unit_price.trim() || null,
                line_total: row.line_total.trim() || null,
              })),
            }
          : {
              destination,
              shopping_items: activeRows.map((row) => ({
                name: row.name.trim(),
                category: row.category,
                quantity: row.quantity.trim(),
                unit: row.unit as ItemUnit,
                notes: row.notes.trim() || null,
              })),
            };

      const result = await confirmDocumentImport(activeHousehold.id, selectedDoc.id, payload);
      setImports((prev) =>
        prev.map((entry) => (entry.id === result.document.id ? result.document : entry)),
      );
      syncReviewState(result.document);
      toast.success(
        destination === "INVENTORY"
          ? "Items confirmed and added to pantry inventory."
          : "Items confirmed and added to shopping list.",
      );
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Could not confirm import."));
    } finally {
      setIsConfirming(false);
    }
  };

  const handleDeleteConfirm = async () => {
    if (!activeHousehold || !deletingDoc) return;
    setIsDeleting(true);
    try {
      await deleteDocumentImport(activeHousehold.id, deletingDoc.id);
      const remaining = imports.filter((entry) => entry.id !== deletingDoc.id);
      setImports(remaining);
      if (selectedId === deletingDoc.id) {
        const nextDoc = remaining[0] ?? null;
        setSelectedId(nextDoc?.id ?? null);
        syncReviewState(nextDoc);
      }
      setDeletingDoc(null);
      toast.success("Deleted document import and stored file.");
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to delete document."));
    } finally {
      setIsDeleting(false);
    }
  };

  if (householdLoading) {
    return <LoadingSpinner label="Loading households…" />;
  }

  if (!activeHousehold) {
    return (
      <div className="space-y-6">
        <header>
          <h1 className="text-2xl font-bold tracking-tight text-stone-900">Document Scanner</h1>
        </header>
        <EmptyState
          icon={<HouseholdsIcon className="h-6 w-6" />}
          title="No household selected"
          description="Create or join a household first to scan receipts and handwritten grocery lists."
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

  return (
    <div className="space-y-6">
      <header>
        <p className="text-xs font-semibold tracking-wider text-emerald-700 uppercase">
          {activeHousehold.name}
        </p>
        <h1 className="mt-0.5 text-2xl font-bold tracking-tight text-stone-900">
          Document Scanner
        </h1>
        <p className="mt-1 text-sm text-stone-500">
          Upload receipts or handwritten grocery lists to extract items. Nothing is added to your
          inventory or shopping list until you review and confirm.
        </p>
      </header>

      {/* Upload Area */}
      <section
        aria-label="Upload document"
        onDragOver={(event) => {
          event.preventDefault();
          setIsDragging(true);
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={handleDrop}
        className={`flex flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-8 text-center transition ${
          isDragging
            ? "border-emerald-600 bg-emerald-50/70"
            : "border-stone-300 bg-white hover:border-stone-400"
        }`}
      >
        <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-50 text-emerald-700">
          <ScanIcon className="h-6 w-6" />
        </div>
        <p className="mt-3 text-sm font-semibold text-stone-900">
          Drag and drop a receipt, list, or PDF here
        </p>
        <p className="mt-1 text-xs text-stone-500">
          Supported: JPG, JPEG, PNG, PDF · Max 10 MB · Up to 5 PDF pages
        </p>
        <input
          ref={fileInputRef}
          type="file"
          accept=".jpg,.jpeg,.png,.pdf,image/jpeg,image/png,application/pdf"
          className="hidden"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void handleFileUpload(file);
          }}
        />
        <button
          type="button"
          disabled={isUploading}
          onClick={() => fileInputRef.current?.click()}
          className="mt-4 inline-flex h-10 items-center justify-center rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-800 disabled:opacity-50"
        >
          {isUploading ? "Uploading…" : "Choose file"}
        </button>
      </section>

      {error && <ErrorBanner message={error} onRetry={() => void loadImports()} />}

      {loadingList && imports.length === 0 ? (
        <LoadingSpinner label="Loading import history…" />
      ) : imports.length === 0 ? (
        <EmptyState
          icon={<ScanIcon className="h-6 w-6" />}
          title="No documents imported yet"
          description="Upload a receipt or grocery list above to extract items and review them before saving."
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-12">
          {/* Import History */}
          <section className="space-y-2.5 lg:col-span-4">
            <h2 className="px-1 text-xs font-semibold tracking-wider text-stone-400 uppercase">
              Import history ({imports.length})
            </h2>
            <ul className="space-y-2">
              {imports.map((doc) => {
                const selected = doc.id === selectedDoc?.id;
                return (
                  <li key={doc.id}>
                    <button
                      type="button"
                      onClick={() => handleSelectDoc(doc)}
                      className={`w-full rounded-2xl border p-3.5 text-left transition ${
                        selected
                          ? "border-emerald-600 bg-emerald-50/50 shadow-sm"
                          : "border-stone-200/80 bg-white hover:border-stone-300"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <p className="truncate text-sm font-semibold text-stone-900">
                          {doc.original_filename}
                        </p>
                        <span
                          className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ring-1 ring-inset ${
                            STATUS_STYLES[doc.processing_status]
                          }`}
                        >
                          {doc.processing_status}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-stone-500">
                        {doc.document_type.replace("_", " ")} · {formatFileSize(doc.file_size_bytes)}{" "}
                        · {formatRelativeTime(doc.created_at)}
                      </p>
                      {doc.is_applied && (
                        <p className="mt-1 text-[11px] font-semibold text-emerald-700">
                          Confirmed &amp; applied
                        </p>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </section>

          {/* Review Workspace */}
          {selectedDoc && (
            <section className="space-y-4 rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm lg:col-span-8">
              <div className="flex flex-col gap-3 border-b border-stone-100 pb-4 sm:flex-row sm:items-start sm:justify-between">
                <div className="min-w-0">
                  <h2 className="truncate text-base font-semibold text-stone-900">
                    {selectedDoc.original_filename}
                  </h2>
                  <p className="mt-0.5 text-xs text-stone-500">
                    {selectedDoc.page_count} page(s) · {formatFileSize(selectedDoc.file_size_bytes)}
                    {selectedDoc.ocr_engine ? ` · Engine: ${selectedDoc.ocr_engine}` : ""}
                    {selectedDoc.ocr_confidence !== null
                      ? ` · OCR confidence: ${selectedDoc.ocr_confidence}%`
                      : ""}
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {!selectedDoc.is_applied && (
                    <button
                      type="button"
                      disabled={isProcessing}
                      onClick={() => void handleProcess(selectedDoc)}
                      className="inline-flex h-9 items-center rounded-xl bg-stone-900 px-3.5 text-xs font-semibold text-white hover:bg-stone-800 disabled:opacity-50"
                    >
                      {isProcessing
                        ? "Processing…"
                        : selectedDoc.processing_status === "PENDING"
                          ? "Process document"
                          : "Reprocess"}
                    </button>
                  )}
                  <button
                    type="button"
                    aria-label="Delete document import"
                    onClick={() => setDeletingDoc(selectedDoc)}
                    className="inline-flex h-9 w-9 items-center justify-center rounded-xl border border-stone-200 text-stone-500 hover:bg-rose-50 hover:text-rose-700"
                  >
                    <TrashIcon className="h-4 w-4" />
                  </button>
                </div>
              </div>

              {selectedDoc.error_message && (
                <div
                  role="alert"
                  className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
                >
                  {selectedDoc.error_message}
                </div>
              )}

              {selectedDoc.is_applied && selectedDoc.applied_summary && (
                <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
                  <p className="font-semibold">
                    Confirmed &amp; applied to{" "}
                    {(selectedDoc.applied_summary.destination === "SHOPPING_LIST" ||
                      selectedDoc.applied_summary.workflow === "HANDWRITTEN_LIST")
                      ? "Shopping List"
                      : "Inventory"}
                    .
                  </p>
                  <p className="mt-1 text-xs">
                    {(selectedDoc.applied_summary.destination === "INVENTORY" ||
                      (!selectedDoc.applied_summary.destination &&
                        selectedDoc.applied_summary.workflow === "RECEIPT"))
                      ? `Created: ${(selectedDoc.applied_summary.created as string[])?.length ?? 0}, Updated: ${(selectedDoc.applied_summary.updated as string[])?.length ?? 0}, Prices saved: ${selectedDoc.applied_summary.prices_recorded ?? 0}`
                      : `Added to shopping list: ${(selectedDoc.applied_summary.added as string[])?.length ?? 0}, Skipped duplicates: ${(selectedDoc.applied_summary.skipped as string[])?.length ?? 0}`}
                  </p>
                </div>
              )}

              {selectedDoc.processing_status === "COMPLETED" && (
                <>
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                    <label
                      htmlFor="doc-classification"
                      className="text-xs font-semibold tracking-wider text-stone-500 uppercase"
                    >
                      Detected document type
                    </label>
                    <select
                      id="doc-classification"
                      disabled={selectedDoc.is_applied}
                      value={selectedDoc.document_type}
                      onChange={(event) =>
                        void handleClassificationChange(
                          selectedDoc,
                          event.target.value as DocumentType,
                        )
                      }
                      className="h-9 rounded-lg border border-stone-200 bg-white px-3 text-sm font-medium text-stone-800 disabled:opacity-60"
                    >
                      <option value="RECEIPT">Receipt</option>
                      <option value="HANDWRITTEN_LIST">Handwritten list</option>
                      <option value="UNKNOWN">Unknown</option>
                    </select>
                  </div>

                  {selectedDoc.extracted_data?.warnings &&
                    selectedDoc.extracted_data.warnings.length > 0 && (
                      <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-800">
                        {selectedDoc.extracted_data.warnings.map((warning) => (
                          <p key={warning}>• {warning}</p>
                        ))}
                      </div>
                    )}

                  {selectedDoc.document_type === "RECEIPT" && !selectedDoc.is_applied && (
                    <div className="grid gap-3 sm:grid-cols-2">
                      <div>
                        <label
                          htmlFor="receipt-store"
                          className="mb-1 block text-xs font-medium text-stone-600"
                        >
                          Store name
                        </label>
                        <input
                          id="receipt-store"
                          type="text"
                          value={storeName}
                          onChange={(event) => setStoreName(event.target.value)}
                          placeholder="Unknown store"
                          className="h-9 w-full rounded-lg border border-stone-200 px-3 text-sm"
                        />
                      </div>
                      <div>
                        <label
                          htmlFor="receipt-date"
                          className="mb-1 block text-xs font-medium text-stone-600"
                        >
                          Purchase date
                        </label>
                        <input
                          id="receipt-date"
                          type="date"
                          value={purchaseDate}
                          onChange={(event) => setPurchaseDate(event.target.value)}
                          className="h-9 w-full rounded-lg border border-stone-200 px-3 text-sm"
                        />
                      </div>
                    </div>
                  )}

                  {!selectedDoc.is_applied && (
                    <div className="space-y-4">
                      <div className="flex items-center justify-between">
                        <h3 className="text-sm font-semibold text-stone-900">
                          Review extracted items ({rows.length})
                        </h3>
                        <button
                          type="button"
                          onClick={addEmptyRow}
                          className="inline-flex h-8 items-center gap-1 rounded-lg border border-stone-200 bg-white px-2.5 text-xs font-semibold text-stone-700 hover:bg-stone-50"
                        >
                          <PlusIcon className="h-3.5 w-3.5" />
                          Add row
                        </button>
                      </div>

                      <div className="space-y-2.5">
                        {rows.map((row) => (
                          <div
                            key={row.localId}
                            className={`space-y-2 rounded-xl border p-3 ${
                              row.needs_review
                                ? "border-amber-300 bg-amber-50/40"
                                : "border-stone-200 bg-stone-50/40"
                            }`}
                          >
                            {row.needs_review && row.review_reasons.length > 0 && (
                              <p className="text-[11px] font-medium text-amber-800">
                                Review needed: {row.review_reasons.join(", ")}
                              </p>
                            )}

                            <div className="grid grid-cols-2 gap-2 sm:grid-cols-12">
                              <input
                                type="text"
                                aria-label="Item name"
                                placeholder="Item name"
                                value={row.name}
                                onChange={(event) => updateRow(row.localId, { name: event.target.value })}
                                className="col-span-2 h-9 rounded-lg border border-stone-200 bg-white px-2.5 text-sm sm:col-span-4"
                              />
                              <select
                                aria-label="Category"
                                value={row.category}
                                onChange={(event) =>
                                  updateRow(row.localId, {
                                    category: event.target.value as ItemCategory,
                                  })
                                }
                                className="h-9 rounded-lg border border-stone-200 bg-white px-2 text-xs sm:col-span-3"
                              >
                                {CATEGORIES.map((cat) => (
                                  <option key={cat} value={cat}>
                                    {cat}
                                  </option>
                                ))}
                              </select>
                              <input
                                type="text"
                                inputMode="decimal"
                                aria-label="Quantity"
                                placeholder="Qty"
                                value={row.quantity}
                                onChange={(event) =>
                                  updateRow(row.localId, { quantity: event.target.value })
                                }
                                className="h-9 rounded-lg border border-stone-200 bg-white px-2.5 text-sm sm:col-span-2"
                              />
                              <select
                                aria-label="Unit"
                                value={row.unit}
                                onChange={(event) =>
                                  updateRow(row.localId, {
                                    unit: event.target.value as ItemUnit | "",
                                  })
                                }
                                className={`h-9 rounded-lg border bg-white px-2 text-xs sm:col-span-2 ${
                                  !row.unit ? "border-amber-400 text-amber-800" : "border-stone-200"
                                }`}
                              >
                                <option value="">Unit…</option>
                                {UNITS.map((u) => (
                                  <option key={u} value={u}>
                                    {u}
                                  </option>
                                ))}
                              </select>
                              <button
                                type="button"
                                aria-label="Remove row"
                                onClick={() => removeRow(row.localId)}
                                className="flex h-9 items-center justify-center rounded-lg border border-stone-200 bg-white text-stone-500 hover:bg-rose-50 hover:text-rose-700 sm:col-span-1"
                              >
                                <TrashIcon className="h-4 w-4" />
                              </button>
                            </div>

                            {destination === "INVENTORY" ? (
                              <div className="grid grid-cols-2 gap-2 sm:grid-cols-12">
                                <select
                                  aria-label="Inventory action"
                                  value={row.action}
                                  onChange={(event) =>
                                    updateRow(row.localId, {
                                      action: event.target.value as ReceiptConfirmAction,
                                    })
                                  }
                                  className="h-9 rounded-lg border border-stone-200 bg-white px-2 text-xs sm:col-span-3"
                                >
                                  <option value="create">Create new item</option>
                                  <option value="increase">Increase existing</option>
                                  <option value="skip">Skip row</option>
                                </select>

                                {row.action === "increase" ? (
                                  <select
                                    aria-label="Match existing inventory item"
                                    value={row.existing_inventory_item_id}
                                    onChange={(event) =>
                                      updateRow(row.localId, {
                                        existing_inventory_item_id: event.target.value,
                                      })
                                    }
                                    className="col-span-1 h-9 rounded-lg border border-stone-200 bg-white px-2 text-xs sm:col-span-5"
                                  >
                                    <option value="">Select inventory item…</option>
                                    {inventoryItems.map((inv) => (
                                      <option key={inv.id} value={inv.id}>
                                        {inv.name} ({inv.unit})
                                      </option>
                                    ))}
                                  </select>
                                ) : (
                                  <div className="hidden sm:col-span-5 sm:block" />
                                )}

                                <input
                                  type="text"
                                  inputMode="decimal"
                                  aria-label="Unit price"
                                  placeholder="Unit price"
                                  value={row.unit_price}
                                  onChange={(event) =>
                                    updateRow(row.localId, { unit_price: event.target.value })
                                  }
                                  className="h-9 rounded-lg border border-stone-200 bg-white px-2.5 text-xs sm:col-span-2"
                                />
                                <input
                                  type="text"
                                  inputMode="decimal"
                                  aria-label="Line total"
                                  placeholder="Line total"
                                  value={row.line_total}
                                  onChange={(event) =>
                                    updateRow(row.localId, { line_total: event.target.value })
                                  }
                                  className="h-9 rounded-lg border border-stone-200 bg-white px-2.5 text-xs sm:col-span-2"
                                />
                              </div>
                            ) : destination === "SHOPPING_LIST" ? (
                              <input
                                type="text"
                                aria-label="Notes"
                                placeholder="Optional note…"
                                value={row.notes}
                                onChange={(event) =>
                                  updateRow(row.localId, { notes: event.target.value })
                                }
                                className="h-9 w-full rounded-lg border border-stone-200 bg-white px-2.5 text-xs"
                              />
                            ) : null}
                          </div>
                        ))}
                      </div>

                      {/* Destination Selection */}
                      <fieldset className="space-y-2.5 border-t border-stone-100 pt-4">
                        <legend className="text-sm font-semibold text-stone-900">
                          Where would you like to add these items?
                        </legend>
                        <div className="grid gap-3 sm:grid-cols-2">
                          <label
                            className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3.5 transition ${
                              destination === "INVENTORY"
                                ? "border-emerald-600 bg-emerald-50/60 ring-1 ring-emerald-600"
                                : "border-stone-200 bg-white hover:border-stone-300"
                            }`}
                          >
                            <input
                              type="radio"
                              name="import-destination"
                              value="INVENTORY"
                              checked={destination === "INVENTORY"}
                              onChange={() => setDestination("INVENTORY")}
                              className="mt-1 h-4 w-4 accent-emerald-700"
                            />
                            <div className="min-w-0">
                              <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-stone-900">
                                <InventoryIcon className="h-4 w-4 text-emerald-700" />
                                Inventory
                              </span>
                              <p className="mt-0.5 text-xs text-stone-500">
                                Create new items or increment existing stock. Preserves receipt prices.
                              </p>
                            </div>
                          </label>

                          <label
                            className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3.5 transition ${
                              destination === "SHOPPING_LIST"
                                ? "border-emerald-600 bg-emerald-50/60 ring-1 ring-emerald-600"
                                : "border-stone-200 bg-white hover:border-stone-300"
                            }`}
                          >
                            <input
                              type="radio"
                              name="import-destination"
                              value="SHOPPING_LIST"
                              checked={destination === "SHOPPING_LIST"}
                              onChange={() => setDestination("SHOPPING_LIST")}
                              className="mt-1 h-4 w-4 accent-emerald-700"
                            />
                            <div className="min-w-0">
                              <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-stone-900">
                                <ShoppingCartIcon className="h-4 w-4 text-emerald-700" />
                                Shopping List
                              </span>
                              <p className="mt-0.5 text-xs text-stone-500">
                                Add items to buy later. Skips duplicate pending items and leaves stock unchanged.
                              </p>
                            </div>
                          </label>
                        </div>
                      </fieldset>

                      <div className="flex flex-col items-start justify-between gap-3 pt-1 sm:flex-row sm:items-center">
                        <p className="text-xs text-stone-500">
                          {destination === "INVENTORY"
                            ? "Receipt prices are stored separately from inventory quantities."
                            : destination === "SHOPPING_LIST"
                              ? "Duplicate pending shopping list items will be skipped automatically."
                              : "Select Inventory or Shopping List above to confirm."}
                        </p>
                        <button
                          type="button"
                          disabled={isConfirming || !destination}
                          onClick={() => void handleConfirm()}
                          className="inline-flex h-10 shrink-0 items-center justify-center rounded-xl bg-emerald-700 px-5 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-800 disabled:opacity-45"
                        >
                          {isConfirming
                            ? "Applying…"
                            : destination === "INVENTORY"
                              ? "Confirm & Add to Inventory"
                              : destination === "SHOPPING_LIST"
                                ? "Confirm & Add to Shopping List"
                                : "Select a Destination to Confirm"}
                        </button>
                      </div>
                    </div>
                  )}

                  {selectedDoc.extracted_text !== null && (
                    <details className="rounded-xl border border-stone-200 bg-stone-50 px-4 py-3">
                      <summary className="cursor-pointer text-xs font-semibold text-stone-700">
                        View original OCR text
                      </summary>
                      <pre className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap text-xs text-stone-600">
                        {selectedDoc.extracted_text || "(No text extracted)"}
                      </pre>
                    </details>
                  )}
                </>
              )}
            </section>
          )}
        </div>
      )}

      <ConfirmDialog
        open={Boolean(deletingDoc)}
        title="Delete document import?"
        description={`"${deletingDoc?.original_filename ?? ""}" and its stored file will be permanently removed.`}
        confirmLabel="Delete import"
        isBusy={isDeleting}
        onCancel={() => setDeletingDoc(null)}
        onConfirm={() => void handleDeleteConfirm()}
      />
    </div>
  );
}
