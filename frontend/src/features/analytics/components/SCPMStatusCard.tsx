"use client";

import { useState } from "react";
import {
  Brain,
  Cpu,
  RefreshCw,
  AlertCircle,
  CheckCircle2,
  Clock,
  TrendingUp,
  TrendingDown,
  Info,
} from "lucide-react";
import { Button } from "@/shared/components/ui/button";
import {
  personalizationApi,
  type ModelStatusResponse,
  type SCPMExplanationResponse,
  type SCPMModelStatus,
  type TrainResponse,
} from "@/features/analytics/data/analyticsApi";

interface SCPMStatusCardProps {
  scpmStatus: SCPMModelStatus | undefined;
  detailedStatus?: ModelStatusResponse | undefined;
  explanation?: SCPMExplanationResponse | undefined;
  onRetrain?: () => void | Promise<void>;
}

function MetricPill({ label, value }: { label: string; value: string | number | null | undefined }) {
  return (
    <div className="flex flex-col gap-0.5 bg-ink-50 dark:bg-ink-800 rounded-xl px-3 py-2">
      <span className="text-[10px] font-semibold text-ink-400 uppercase tracking-wide">{label}</span>
      <span className="text-sm font-bold text-ink-900 dark:text-white">
        {value === null || value === undefined ? "N/A" : value}
      </span>
    </div>
  );
}

export function SCPMStatusCard({
  scpmStatus,
  detailedStatus,
  explanation,
  onRetrain,
}: SCPMStatusCardProps) {
  const [training, setTraining] = useState(false);
  const [lastTrainResponse, setLastTrainResponse] = useState<TrainResponse | null>(null);
  const [trainError, setTrainError] = useState<string | null>(null);

  const handleTrain = async () => {
    setTraining(true);
    setTrainError(null);
    try {
      const result = await personalizationApi.trainModel();
      setLastTrainResponse(result);
      await onRetrain?.();
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "Training request failed.";
      setTrainError(msg);
    } finally {
      setTraining(false);
    }
  };

  if (!scpmStatus?.available && !detailedStatus) {
    return (
      <div className="bg-white dark:bg-ink-900 p-6 rounded-2xl border border-ink-100 dark:border-ink-700 shadow-sm flex flex-col gap-3">
        <h2 className="text-base font-bold text-ink-900 dark:text-white flex items-center gap-2">
          <Cpu className="h-5 w-5 text-brand-600" /> Personalization Model (SCPM)
        </h2>
        <p className="text-sm text-ink-400">Loading model status…</p>
      </div>
    );
  }

  const isActive = detailedStatus?.active ?? scpmStatus?.active === true;
  const statusLabel = detailedStatus?.status ?? scpmStatus?.status ?? (isActive ? "active" : "cold_start");
  const modelVersion = detailedStatus?.model_version ?? scpmStatus?.model_version ?? "N/A";
  const sampleCount = detailedStatus?.sample_count ?? scpmStatus?.sample_count ?? 0;
  const positiveCount = detailedStatus?.positive_count ?? scpmStatus?.positive_count ?? 0;
  const negativeCount = detailedStatus?.negative_count ?? scpmStatus?.negative_count ?? 0;
  const rawAccuracy = detailedStatus ? detailedStatus.accuracy : scpmStatus?.accuracy;
  const rawBaseline = detailedStatus ? detailedStatus.baseline_accuracy : scpmStatus?.baseline_accuracy;
  const rawF1 = detailedStatus ? detailedStatus.f1 : scpmStatus?.f1;
  const rawTrainedAt = detailedStatus?.trained_at ?? scpmStatus?.trained_at ?? null;
  const pendingRecords = detailedStatus?.records_since_last_train ?? scpmStatus?.records_since_last_train ?? 0;

  // Never display 0% when accuracy is null/unavailable
  const accuracy = rawAccuracy != null ? `${(rawAccuracy * 100).toFixed(1)}%` : "N/A";
  const baselineAccuracy = rawBaseline != null ? `${(rawBaseline * 100).toFixed(1)}%` : "N/A";
  const f1 = rawF1 != null ? rawF1.toFixed(3) : "N/A";
  const trainedAtDisplay = rawTrainedAt ? new Date(rawTrainedAt).toLocaleString() : "Never trained";

  const totalLabeled = positiveCount + negativeCount;
  const posPct = totalLabeled > 0 ? Math.round((positiveCount / totalLabeled) * 100) : 0;
  const negPct = totalLabeled > 0 ? 100 - posPct : 0;

  const statusColor = isActive
    ? "bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-900/30 dark:text-emerald-300 dark:border-emerald-800"
    : "bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-900/30 dark:text-amber-300 dark:border-amber-800";
  const StatusIcon = isActive ? CheckCircle2 : Clock;

  const evaluationUnavailableReason =
    rawAccuracy == null
      ? sampleCount < 20
        ? `Evaluation unavailable (n=${sampleCount} < 20): holdout validation metrics require at least 20 labeled samples. Model predictions still run when ≥10 balanced samples are present.`
        : "Evaluation unavailable: train the model or provide balanced labeled feedback to compute holdout metrics."
      : null;

  return (
    <div className="bg-white dark:bg-ink-900 p-6 rounded-2xl border border-ink-100 dark:border-ink-700 shadow-sm flex flex-col gap-4">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <h2 className="text-base font-bold text-ink-900 dark:text-white flex items-center gap-2">
              <Cpu className="h-5 w-5 text-brand-600" /> Personalization Model (SCPM)
            </h2>
            {modelVersion !== "N/A" && (
              <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-ink-100 dark:bg-ink-800 text-ink-600 dark:text-ink-300">
                {modelVersion}
              </span>
            )}
          </div>
          <p className="text-xs text-ink-400 mt-0.5">
            SmartTrip Cognitive Personalization Model — real-time ML scoring trained from your trip feedback
          </p>
        </div>

        <span className={`inline-flex items-center gap-1.5 text-xs font-semibold px-2.5 py-1 rounded-full border ${statusColor}`}>
          <StatusIcon className="h-3.5 w-3.5" />
          {isActive ? "Active" : `Inactive (${statusLabel})`}
        </span>
      </div>

      {/* Personalization source & timestamp */}
      <div className="flex flex-wrap items-center justify-between gap-2 bg-brand-50 dark:bg-brand-900/20 rounded-xl px-3.5 py-2.5">
        <div className="flex items-center gap-2">
          <Brain className="h-4 w-4 text-brand-600 shrink-0" />
          <p className="text-xs text-brand-700 dark:text-brand-300 font-medium">
            {scpmStatus?.personalization_source ??
              (isActive ? "SCPM (trained ML model)" : "heuristic (cold-start)")}
          </p>
        </div>
        <span className="text-[11px] text-ink-500 dark:text-ink-400">
          Last trained: {trainedAtDisplay}
        </span>
      </div>

      {/* Metrics grid */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
        <MetricPill label="Training Samples" value={sampleCount} />
        <MetricPill label="Positive (Likes)" value={positiveCount} />
        <MetricPill label="Negative (Rejects)" value={negativeCount} />
        <MetricPill label="Model Accuracy" value={accuracy} />
        <MetricPill label="Baseline Accuracy" value={baselineAccuracy} />
        <MetricPill label="F1 Score" value={f1} />
      </div>

      {/* Positive / Negative class distribution */}
      {totalLabeled > 0 && (
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-[11px] text-ink-500 dark:text-ink-400">
            <span>Feedback Distribution ({positiveCount} positive · {negativeCount} negative)</span>
            <span>{posPct}% / {negPct}%</span>
          </div>
          <div className="h-2 w-full rounded-full bg-ink-100 dark:bg-ink-800 overflow-hidden flex">
            <div
              className="h-full bg-emerald-500 transition-all"
              style={{ width: `${posPct}%` }}
              title={`Positive: ${positiveCount} (${posPct}%)`}
            />
            <div
              className="h-full bg-rose-400 transition-all"
              style={{ width: `${negPct}%` }}
              title={`Negative: ${negativeCount} (${negPct}%)`}
            />
          </div>
        </div>
      )}

      {/* Evaluation status explanation */}
      {evaluationUnavailableReason ? (
        <div className="flex items-start gap-2 bg-slate-50 dark:bg-ink-800/70 border border-ink-100 dark:border-ink-700 rounded-xl px-3.5 py-2.5">
          <Info className="h-4 w-4 text-ink-500 shrink-0 mt-0.5" />
          <div className="text-xs text-ink-600 dark:text-ink-300">
            <span className="font-semibold">Evaluation Status: Unavailable — </span>
            {evaluationUnavailableReason}
          </div>
        </div>
      ) : (
        rawAccuracy != null && (
          <div className="flex items-start gap-2 bg-emerald-50/60 dark:bg-emerald-900/10 border border-emerald-200/70 dark:border-emerald-800/50 rounded-xl px-3.5 py-2.5">
            <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0 mt-0.5" />
            <div className="text-xs text-emerald-800 dark:text-emerald-300">
              <span className="font-semibold">Evaluation Status: Evaluated — </span>
              Holdout accuracy is {accuracy} compared against majority-class baseline of {baselineAccuracy}.
            </div>
          </div>
        )
      )}

      {/* Cold-start guidance */}
      {!isActive && (
        <div className="flex items-start gap-2 bg-amber-50 dark:bg-amber-900/20 rounded-xl px-3.5 py-2.5">
          <AlertCircle className="h-4 w-4 text-amber-500 shrink-0 mt-0.5" />
          <p className="text-xs text-amber-700 dark:text-amber-300">
            Need ≥10 total feedback events (≥3 likes, ≥3 dislikes) to activate the ML model. Currently{" "}
            {sampleCount} recorded ({positiveCount} likes, {negativeCount} dislikes). Accept or reject activities
            in your itineraries to train the model.
          </p>
        </div>
      )}

      {/* Feature Importance Breakdown (only when active and returned by backend) */}
      {explanation?.active &&
        (explanation.top_positive_features.length > 0 || explanation.top_negative_features.length > 0) && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
            <div className="rounded-xl border border-ink-100 dark:border-ink-800 p-3 bg-ink-50/50 dark:bg-ink-800/40">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-400 flex items-center gap-1.5 mb-2">
                <TrendingUp className="h-3.5 w-3.5" /> Top Positive Signals
              </p>
              <div className="flex flex-col gap-1.5">
                {explanation.top_positive_features.slice(0, 4).map((item) => (
                  <div key={item.feature} className="flex items-center justify-between text-xs">
                    <span className="text-ink-700 dark:text-ink-200 truncate">{item.feature}</span>
                    <span className="font-mono font-semibold text-emerald-600 dark:text-emerald-400">
                      +{item.coefficient.toFixed(3)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
            <div className="rounded-xl border border-ink-100 dark:border-ink-800 p-3 bg-ink-50/50 dark:bg-ink-800/40">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-rose-700 dark:text-rose-400 flex items-center gap-1.5 mb-2">
                <TrendingDown className="h-3.5 w-3.5" /> Top Negative Signals
              </p>
              <div className="flex flex-col gap-1.5">
                {explanation.top_negative_features.slice(0, 4).map((item) => (
                  <div key={item.feature} className="flex items-center justify-between text-xs">
                    <span className="text-ink-700 dark:text-ink-200 truncate">{item.feature}</span>
                    <span className="font-mono font-semibold text-rose-600 dark:text-rose-400">
                      {item.coefficient.toFixed(3)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

      {/* Train controls & Last Training Result */}
      <div className="flex flex-col gap-2 pt-1 border-t border-ink-100 dark:border-ink-800">
        <div className="flex flex-wrap items-center gap-3">
          <Button
            variant="outline"
            size="sm"
            className="flex items-center gap-2"
            onClick={handleTrain}
            disabled={training}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${training ? "animate-spin" : ""}`} />
            {training ? "Training…" : "Train / Retrain Model"}
          </Button>
          {pendingRecords > 0 && (
            <span className="text-xs text-brand-600 dark:text-brand-400 font-medium">
              {pendingRecords} new feedback event{pendingRecords === 1 ? "" : "s"} since last train
            </span>
          )}
        </div>

        {lastTrainResponse && (
          <div className="rounded-xl bg-ink-50 dark:bg-ink-800 px-3.5 py-2.5 text-xs flex flex-col gap-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-ink-800 dark:text-white">
                Last Training Run ({lastTrainResponse.status}):
              </span>
              <span className="text-ink-600 dark:text-ink-300">
                {lastTrainResponse.sample_count} samples ({lastTrainResponse.positive_count} positive,{" "}
                {lastTrainResponse.negative_count} negative) · Accuracy:{" "}
                {lastTrainResponse.accuracy != null
                  ? `${(lastTrainResponse.accuracy * 100).toFixed(1)}%`
                  : "N/A (n < 20)"}{" "}
                · Baseline:{" "}
                {lastTrainResponse.baseline_accuracy != null
                  ? `${(lastTrainResponse.baseline_accuracy * 100).toFixed(1)}%`
                  : "N/A"}
              </span>
            </div>
            <p className="text-emerald-700 dark:text-emerald-400 font-medium">
              {lastTrainResponse.message}
            </p>
          </div>
        )}

        {!lastTrainResponse && detailedStatus?.message && (
          <p className="text-xs text-ink-500 dark:text-ink-400">{detailedStatus.message}</p>
        )}

        {trainError && <p className="text-xs text-red-500">{trainError}</p>}
      </div>
    </div>
  );
}
