import { useCallback, useEffect, useState } from "react";

import { getApiErrorMessage } from "../lib/api";
import { formatExpiryDate, formatQuantity, formatRelativeTime } from "../lib/format";
import {
  generateConsumptionSuggestions,
  getConsumptionAnalytics,
  getConsumptionPredictions,
  getConsumptionTrends,
  getPredictionHistory,
  listConsumptionSuggestions,
  refreshConsumptionPredictions,
  respondToConsumptionSuggestion,
} from "../services/consumptionService";
import type {
  AnalyticsPeriod,
  ConsumptionAnalyticsResponse,
  ConsumptionSuggestion,
  ConsumptionTrend,
  ConsumptionTrendsResponse,
  PredictionAccuracySummary,
  PredictionConfidence,
  SuggestionRejectReason,
} from "../types/api";
import { useToast } from "../context/ToastContext";
import { ConsumptionTrendChart } from "./ConsumptionTrendChart";
import { EmptyState, ErrorBanner, LoadingSpinner } from "./EmptyState";
import { ActivityIcon } from "./Icons";

interface ConsumptionIntelligenceSectionProps {
  householdId: string;
  refreshSignal: number;
  onConsumptionChanged: () => void;
}

const CONFIDENCE_STYLES: Record<PredictionConfidence, string> = {
  HIGH: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  MEDIUM: "bg-sky-50 text-sky-700 ring-sky-200",
  LOW: "bg-amber-50 text-amber-700 ring-amber-200",
  INSUFFICIENT_DATA: "bg-stone-100 text-stone-600 ring-stone-200",
};

const CONFIDENCE_LABELS: Record<PredictionConfidence, string> = {
  HIGH: "High confidence",
  MEDIUM: "Medium confidence",
  LOW: "Low confidence",
  INSUFFICIENT_DATA: "Insufficient data",
};

const TREND_LABELS: Record<ConsumptionTrend, string> = {
  INCREASING: "Rising",
  DECREASING: "Falling",
  STABLE: "Stable",
  INSUFFICIENT_DATA: "No trend yet",
};

const TREND_STYLES: Record<ConsumptionTrend, string> = {
  INCREASING: "text-amber-700",
  DECREASING: "text-emerald-700",
  STABLE: "text-stone-600",
  INSUFFICIENT_DATA: "text-stone-400",
};

const PATTERN_LABELS: Record<string, string> = {
  frequent_daily: "Frequent daily",
  regular: "Regular",
  low_consistent: "Low & consistent",
  variable: "Variable",
  insufficient_history: "Learning",
};

const REJECT_REASON_OPTIONS: { value: SuggestionRejectReason; label: string }[] = [
  { value: "TOO_HIGH", label: "Prediction is too high" },
  { value: "TOO_LOW", label: "Prediction is too low" },
  { value: "NOT_CONSUMED", label: "Item is not being consumed" },
  { value: "SPOILED_DISCARDED", label: "Item was spoiled or discarded" },
  { value: "TRANSFERRED", label: "Stock was transferred" },
  { value: "OTHER", label: "Other" },
];

export function ConsumptionIntelligenceSection({
  householdId,
  refreshSignal,
  onConsumptionChanged,
}: ConsumptionIntelligenceSectionProps) {
  const toast = useToast();
  const [period, setPeriod] = useState<AnalyticsPeriod>("weekly");
  const [analytics, setAnalytics] = useState<ConsumptionAnalyticsResponse | null>(null);
  const [trends, setTrends] = useState<ConsumptionTrendsResponse | null>(null);
  const [lastGeneratedAt, setLastGeneratedAt] = useState<string | null>(null);
  const [suggestions, setSuggestions] = useState<ConsumptionSuggestion[]>([]);
  const [accuracy, setAccuracy] = useState<PredictionAccuracySummary | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [isGenerating, setIsGenerating] = useState(false);
  const [busySuggestionId, setBusySuggestionId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editQty, setEditQty] = useState("");
  const [rejectingId, setRejectingId] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState<SuggestionRejectReason>("TOO_HIGH");
  const [rejectNote, setRejectNote] = useState("");
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      setIsLoading(true);
      setError(null);
      try {
        const [analyticsRes, trendsRes, predictionsRes, suggestionsRes, historyRes] =
          await Promise.all([
            getConsumptionAnalytics(householdId, period, signal),
            getConsumptionTrends(householdId, period, signal),
            getConsumptionPredictions(householdId, signal),
            listConsumptionSuggestions(householdId, "PENDING", signal),
            getPredictionHistory(householdId, undefined, signal),
          ]);
        setAnalytics(analyticsRes);
        setTrends(trendsRes);
        setLastGeneratedAt(predictionsRes.generated_at ?? null);
        setSuggestions(suggestionsRes);
        setAccuracy(historyRes.accuracy);
      } catch (err) {
        if (signal?.aborted) return;
        setError(getApiErrorMessage(err, "Unable to load consumption intelligence."));
      } finally {
        if (!signal?.aborted) setIsLoading(false);
      }
    },
    [householdId, period],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData, refreshSignal]);

  const handleRefreshForecast = async () => {
    if (isRefreshing) return;
    setIsRefreshing(true);
    try {
      const refreshed = await refreshConsumptionPredictions(householdId);
      setLastGeneratedAt(refreshed.generated_at ?? new Date().toISOString());
      if (refreshed.items.length === 0) {
        toast.success("Forecast checked — log more usage to generate item predictions.");
      } else {
        toast.success(`Refreshed ${refreshed.items.length} item forecast(s).`);
      }
      await loadData();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to refresh forecasts."));
    } finally {
      setIsRefreshing(false);
    }
  };

  const handleGenerateSuggestions = async () => {
    setIsGenerating(true);
    try {
      const created = await generateConsumptionSuggestions(householdId);
      if (created.length === 0) {
        toast.success("No new suggestions right now (need steady history and unlogged items).");
      } else {
        toast.success(`Generated ${created.length} consumption suggestion(s).`);
      }
      await loadData();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to generate suggestions."));
    } finally {
      setIsGenerating(false);
    }
  };

  const handleRespond = async (
    suggestion: ConsumptionSuggestion,
    action: "CONFIRM" | "EDIT" | "REJECT" | "IGNORE",
    options?: {
      quantityConsumed?: string;
      rejectReason?: SuggestionRejectReason;
      rejectNote?: string;
    },
  ) => {
    setBusySuggestionId(suggestion.id);
    try {
      await respondToConsumptionSuggestion(householdId, suggestion.id, {
        action,
        quantity_consumed: action === "EDIT" ? options?.quantityConsumed : undefined,
        reject_reason: action === "REJECT" ? options?.rejectReason : undefined,
        reject_note:
          action === "REJECT" && options?.rejectReason === "OTHER"
            ? options?.rejectNote?.trim() || null
            : undefined,
      });
      if (action === "CONFIRM" || action === "EDIT") {
        toast.success(`Logged confirmed usage for ${suggestion.item_name}.`);
        onConsumptionChanged();
      } else if (action === "REJECT") {
        toast.success(`Rejected suggestion for ${suggestion.item_name}. Stock unchanged.`);
      } else {
        toast.success(`Ignored suggestion for ${suggestion.item_name}. Stock unchanged.`);
      }
      setEditingId(null);
      setEditQty("");
      setRejectingId(null);
      setRejectReason("TOO_HIGH");
      setRejectNote("");
      await loadData();
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Unable to update suggestion."));
    } finally {
      setBusySuggestionId(null);
    }
  };

  return (
    <div className="space-y-5">
      {/* Period Switcher + Overview + Forecast Refresh */}
      <section className="space-y-4 rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-base font-semibold text-stone-900">Household overview</h2>
            <p className="text-xs text-stone-500">
              Rolling statistical window (never resets on calendar month boundaries).
              {lastGeneratedAt ? (
                <>
                  {" "}
                  Last forecast:{" "}
                  <span className="font-medium text-stone-700">
                    {formatRelativeTime(lastGeneratedAt)}
                  </span>
                </>
              ) : (
                <> No saved forecast snapshot yet.</>
              )}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-xl bg-stone-100 p-1">
              {(["daily", "weekly", "monthly"] as const).map((option) => (
                <button
                  key={option}
                  type="button"
                  onClick={() => setPeriod(option)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-semibold capitalize transition ${
                    period === option
                      ? "bg-white text-stone-900 shadow-sm"
                      : "text-stone-600 hover:text-stone-900"
                  }`}
                >
                  {option}
                </button>
              ))}
            </div>
            <button
              type="button"
              disabled={isRefreshing}
              onClick={() => void handleRefreshForecast()}
              className="inline-flex h-9 items-center justify-center rounded-xl bg-emerald-700 px-3.5 text-xs font-semibold text-white transition hover:bg-emerald-800 disabled:opacity-50"
            >
              {isRefreshing ? "Refreshing…" : "Refresh forecast"}
            </button>
          </div>
        </div>

        {analytics && (
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl bg-stone-50 p-3">
              <p className="text-xs text-stone-500">Tracked items</p>
              <p className="mt-1 text-2xl font-bold tabular-nums text-stone-900">
                {analytics.tracked_items_count}
              </p>
            </div>
            <div className="rounded-xl bg-stone-50 p-3">
              <p className="text-xs text-stone-500">Records ({analytics.window_days}d)</p>
              <p className="mt-1 text-2xl font-bold tabular-nums text-stone-900">
                {analytics.total_records}
              </p>
            </div>
            <div className="rounded-xl bg-stone-50 p-3">
              <p className="text-xs text-stone-500">Behavior shifts</p>
              <p className="mt-1 text-2xl font-bold tabular-nums text-stone-900">
                {analytics.behavior_shifts_count}
              </p>
            </div>
            <div className="rounded-xl bg-stone-50 p-3">
              <p className="text-xs text-stone-500">Evaluated forecasts</p>
              <p className="mt-1 text-2xl font-bold tabular-nums text-stone-900">
                {accuracy?.evaluated_count ?? 0}
              </p>
              {accuracy && accuracy.mean_absolute_error !== null && (
                <p className="mt-0.5 text-[11px] text-stone-500">
                  MAE {formatQuantity(accuracy.mean_absolute_error)}
                </p>
              )}
            </div>
          </div>
        )}
      </section>

      {/* Consumption Trends Chart */}
      <section className="space-y-3 rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm">
        <div>
          <h2 className="text-base font-semibold text-stone-900">
            Usage trends ({period})
          </h2>
          <p className="text-xs text-stone-500">
            Historical consumption compared against the current predicted baseline when enough
            recent data exists.
          </p>
        </div>
        <ConsumptionTrendChart series={trends?.series ?? []} />
      </section>

      {/* Optional Smart Consumption Suggestions */}
      <section className="space-y-3 rounded-2xl border border-stone-200/80 bg-white p-5 shadow-sm">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-base font-semibold text-stone-900">Smart consumption suggestions</h2>
            <p className="text-xs text-stone-500">
              Suggestions never deduct inventory automatically. Only confirmed usage updates stock.
            </p>
          </div>
          <button
            type="button"
            disabled={isGenerating}
            onClick={() => void handleGenerateSuggestions()}
            className="inline-flex h-9 items-center justify-center rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 text-xs font-semibold text-emerald-800 transition hover:bg-emerald-100 disabled:opacity-50"
          >
            {isGenerating ? "Checking…" : "Check for suggestions"}
          </button>
        </div>

        {suggestions.length === 0 ? (
          <p className="rounded-xl bg-stone-50 px-4 py-3 text-xs text-stone-500">
            No pending suggestions. Keep recording usage to unlock daily prompts for steady items.
          </p>
        ) : (
          <ul className="space-y-2.5">
            {suggestions.map((suggestion) => {
              const isBusy = busySuggestionId === suggestion.id;
              const isEditing = editingId === suggestion.id;
              const isRejecting = rejectingId === suggestion.id;
              return (
                <li
                  key={suggestion.id}
                  className="rounded-xl border border-stone-200/80 bg-stone-50/70 p-4"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-semibold text-stone-900">{suggestion.item_name}</p>
                    <span
                      className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${CONFIDENCE_STYLES[suggestion.confidence]}`}
                    >
                      {CONFIDENCE_LABELS[suggestion.confidence]}
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-stone-600">{suggestion.message}</p>

                  {isEditing ? (
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      <input
                        type="text"
                        inputMode="decimal"
                        aria-label={`Confirmed quantity for ${suggestion.item_name}`}
                        value={editQty}
                        onChange={(event) => setEditQty(event.target.value)}
                        className="h-9 w-28 rounded-lg border border-stone-300 bg-white px-2.5 text-xs font-medium text-stone-900 focus:border-emerald-600 focus:outline-none"
                      />
                      <span className="text-xs text-stone-500">{suggestion.unit}</span>
                      <button
                        type="button"
                        disabled={isBusy || !editQty.trim() || Number(editQty) <= 0}
                        onClick={() =>
                          void handleRespond(suggestion, "EDIT", {
                            quantityConsumed: editQty.trim(),
                          })
                        }
                        className="h-9 rounded-lg bg-emerald-700 px-3 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-40"
                      >
                        Save &amp; log
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingId(null);
                          setEditQty("");
                        }}
                        className="h-9 rounded-lg border border-stone-200 bg-white px-3 text-xs font-medium text-stone-600 hover:bg-stone-50"
                      >
                        Cancel
                      </button>
                    </div>
                  ) : isRejecting ? (
                    <div className="mt-3 space-y-2 rounded-lg border border-rose-200/80 bg-white p-3">
                      <label className="block text-xs font-medium text-stone-700">
                        Why are you rejecting this suggestion?
                        <select
                          aria-label={`Rejection reason for ${suggestion.item_name}`}
                          value={rejectReason}
                          onChange={(event) =>
                            setRejectReason(event.target.value as SuggestionRejectReason)
                          }
                          className="mt-1 h-9 w-full rounded-lg border border-stone-300 bg-white px-2.5 text-xs text-stone-900 focus:border-emerald-600 focus:outline-none"
                        >
                          {REJECT_REASON_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </label>
                      {rejectReason === "OTHER" && (
                        <input
                          type="text"
                          maxLength={500}
                          aria-label="Rejection explanation"
                          value={rejectNote}
                          onChange={(event) => setRejectNote(event.target.value)}
                          placeholder="Optional explanation…"
                          className="h-9 w-full rounded-lg border border-stone-300 bg-white px-2.5 text-xs text-stone-900 placeholder:text-stone-400 focus:border-emerald-600 focus:outline-none"
                        />
                      )}
                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() =>
                            void handleRespond(suggestion, "REJECT", {
                              rejectReason,
                              rejectNote,
                            })
                          }
                          className="h-8 rounded-lg bg-rose-700 px-3 text-xs font-semibold text-white hover:bg-rose-800 disabled:opacity-50"
                        >
                          Confirm reject
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setRejectingId(null);
                            setRejectReason("TOO_HIGH");
                            setRejectNote("");
                          }}
                          className="h-8 rounded-lg border border-stone-200 bg-white px-3 text-xs font-medium text-stone-600 hover:bg-stone-50"
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="mt-3 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={() => void handleRespond(suggestion, "CONFIRM")}
                        className="h-8 rounded-lg bg-emerald-700 px-3 text-xs font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
                      >
                        Confirm ({formatQuantity(suggestion.suggested_quantity)} {suggestion.unit})
                      </button>
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={() => {
                          setRejectingId(null);
                          setEditingId(suggestion.id);
                          setEditQty(suggestion.suggested_quantity);
                        }}
                        className="h-8 rounded-lg border border-stone-200 bg-white px-3 text-xs font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-50"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={() => {
                          setEditingId(null);
                          setRejectingId(suggestion.id);
                          setRejectReason("TOO_HIGH");
                          setRejectNote("");
                        }}
                        className="h-8 rounded-lg border border-rose-200 bg-white px-3 text-xs font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                      >
                        Reject
                      </button>
                      <button
                        type="button"
                        disabled={isBusy}
                        onClick={() => void handleRespond(suggestion, "IGNORE")}
                        className="h-8 rounded-lg px-2.5 text-xs font-medium text-stone-500 hover:text-stone-700 disabled:opacity-50"
                      >
                        Ignore
                      </button>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {error && <ErrorBanner message={error} onRetry={() => void loadData()} />}

      {/* Per-item Analytics, Forecasts & Stock Depletion */}
      {isLoading && !analytics ? (
        <LoadingSpinner label="Analyzing consumption patterns…" />
      ) : !analytics || analytics.items.length === 0 ? (
        <EmptyState
          icon={<ActivityIcon className="h-6 w-6" />}
          title="Not enough consumption history yet"
          description="Record a few days of grocery usage on the History tab to see averages, trends, and stock duration estimates."
        />
      ) : (
        <section aria-label="Item forecasts" className="space-y-3">
          <h2 className="px-1 text-xs font-semibold tracking-wider text-stone-400 uppercase">
            Most used items &amp; forecasts
          </h2>
          <ul className="grid gap-3 md:grid-cols-2">
            {analytics.items.map((item) => (
              <li
                key={`${item.inventory_item_id ?? item.item_name}-${item.unit}`}
                className="flex flex-col justify-between gap-3 rounded-2xl border border-stone-200/80 bg-white p-4 shadow-sm"
              >
                <div className="space-y-2">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold text-stone-900">
                        {item.item_name}
                      </p>
                      <p className="text-xs text-stone-500">
                        {item.category} · {PATTERN_LABELS[item.pattern_label] ?? item.pattern_label}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {item.inactive_detected && (
                        <span className="inline-flex shrink-0 items-center rounded-full bg-stone-100 px-2 py-0.5 text-[11px] font-semibold text-stone-600 ring-1 ring-stone-200 ring-inset">
                          Inactive
                        </span>
                      )}
                      {(item.outliers_excluded_count ?? 0) > 0 && (
                        <span className="inline-flex shrink-0 items-center rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-700 ring-1 ring-amber-200 ring-inset">
                          {item.outliers_excluded_count} outlier
                          {item.outliers_excluded_count === 1 ? "" : "s"} dampened
                        </span>
                      )}
                      <span
                        className={`inline-flex shrink-0 items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${CONFIDENCE_STYLES[item.confidence]}`}
                      >
                        {CONFIDENCE_LABELS[item.confidence]}
                      </span>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-2 text-xs">
                    <div className="rounded-lg bg-stone-50 p-2.5">
                      <p className="text-stone-500">Avg daily</p>
                      <p className="mt-0.5 font-semibold tabular-nums text-stone-900">
                        {item.avg_daily_consumption
                          ? `${formatQuantity(item.avg_daily_consumption)} ${item.unit}`
                          : "—"}
                      </p>
                    </div>
                    <div className="rounded-lg bg-stone-50 p-2.5">
                      <p className="text-stone-500">Predicted daily</p>
                      <p className="mt-0.5 font-semibold tabular-nums text-stone-900">
                        {item.predicted_daily_quantity
                          ? `${formatQuantity(item.predicted_daily_quantity)} ${item.unit}`
                          : "—"}
                      </p>
                    </div>
                    <div className="rounded-lg bg-stone-50 p-2.5">
                      <p className="text-stone-500">Est. remaining</p>
                      <p className="mt-0.5 font-semibold tabular-nums text-stone-900">
                        {item.estimated_days_remaining !== null
                          ? `~${item.estimated_days_remaining} days`
                          : item.inactive_detected
                            ? "Paused (inactive)"
                            : "Needs more data"}
                      </p>
                      {item.estimated_depletion_date && (
                        <p className="mt-0.5 text-[10px] text-stone-500">
                          Est. out {formatExpiryDate(item.estimated_depletion_date)}
                        </p>
                      )}
                    </div>
                    <div className="rounded-lg bg-stone-50 p-2.5">
                      <p className="text-stone-500">Trend</p>
                      <p className={`mt-0.5 font-semibold ${TREND_STYLES[item.trend_direction]}`}>
                        {TREND_LABELS[item.trend_direction]}
                        {item.trend_change_pct !== null && (
                          <span className="ml-1 tabular-nums">
                            ({item.trend_change_pct > 0 ? "+" : ""}
                            {item.trend_change_pct}%)
                          </span>
                        )}
                      </p>
                    </div>
                  </div>
                </div>

                <div className="space-y-1 border-t border-stone-100 pt-2.5 text-[11px] text-stone-500">
                  <p>
                    Total used:{" "}
                    <span className="font-semibold tabular-nums text-stone-700">
                      {formatQuantity(item.total_consumed)} {item.unit}
                    </span>{" "}
                    across {item.records_used} record(s) · {item.unique_days} day(s) /{" "}
                    {item.span_days}d span
                    {item.avg_weekly_consumption && (
                      <>
                        {" "}
                        · ~{formatQuantity(item.avg_weekly_consumption)} {item.unit}/week
                      </>
                    )}
                  </p>
                  {item.last_consumed_at && (
                    <p>
                      Last consumed {formatRelativeTime(item.last_consumed_at)}
                      {item.days_since_last_consumption !== null &&
                        item.days_since_last_consumption !== undefined &&
                        ` (${item.days_since_last_consumption}d ago)`}
                    </p>
                  )}
                  <p>{item.confidence_reason}</p>
                  {item.behavior_shift_detected && (
                    <p className="font-semibold text-amber-700">
                      Significant change detected compared with earlier usage.
                    </p>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
