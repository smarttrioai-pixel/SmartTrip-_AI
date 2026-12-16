"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Clock,
  Loader2,
  MapPin,
  ShieldCheck,
  Sparkles,
  Star,
  X,
} from "lucide-react";
import { resolveBackendAssetUrl } from "@/core/api/apiClient";
import type { ModificationProposal } from "@/features/chat/domain/types";
import { useConfirmModification } from "@/features/chat/hooks/useChat";
import { cn } from "@/shared/lib/utils";

interface ModificationProposalCardProps {
  proposal: ModificationProposal;
  chatId: string | null;
  onConfirmed?: (message: string) => void;
}

const ACTION_LABELS: Record<string, string> = {
  add_activity: "Add Activity",
  replace_activity: "Replace Activity",
  remove_activity: "Remove Activity",
  move_activity: "Move Activity",
  modify_day: "Modify Schedule",
};

export function ModificationProposalCard({
  proposal,
  chatId,
  onConfirmed,
}: ModificationProposalCardProps) {
  const [status, setStatus] = useState<"pending" | "confirmed" | "discarded">(
    proposal.status ?? "pending"
  );
  const [resultMsg, setResultMsg] = useState<string | null>(null);
  const confirmMutation = useConfirmModification();

  const candidate = proposal.candidate_place;
  const imgUrl = resolveBackendAssetUrl(candidate?.place_enrichment?.image_url);
  const actionLabel = ACTION_LABELS[proposal.action] || "Proposed Modification";

  const handleConfirm = async () => {
    try {
      const res = await confirmMutation.mutateAsync({
        trip_id: proposal.trip_id,
        proposal,
        chat_id: chatId,
      });
      if (res.success) {
        setStatus("confirmed");
        setResultMsg(res.message);
        onConfirmed?.(res.message);
      } else {
        setResultMsg(res.message || "Could not apply change.");
      }
    } catch (err) {
      setResultMsg(err instanceof Error ? err.message : "Failed to save changes.");
    }
  };

  if (status === "discarded") {
    return (
      <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-500">
        Modification cancelled — your saved trip remains unchanged.
      </div>
    );
  }

  return (
    <div
      className={cn(
        "mt-3 rounded-2xl border p-3.5 shadow-2xs transition",
        status === "confirmed"
          ? "border-emerald-300 bg-emerald-50/50"
          : "border-emerald-200 bg-white"
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <Sparkles className="h-3.5 w-3.5 text-emerald-600" />
          <span className="text-xs font-bold uppercase tracking-wide text-emerald-700">
            {actionLabel} • Day {proposal.target_day}
          </span>
        </div>
        <span
          className={cn(
            "rounded-full px-2 py-0.5 text-[10px] font-semibold",
            status === "confirmed"
              ? "bg-emerald-600 text-white"
              : "bg-amber-50 text-amber-800 border border-amber-200"
          )}
        >
          {status === "confirmed" ? "Saved to Trip" : "Confirmation Required"}
        </span>
      </div>

      <p className="mt-1.5 text-xs font-medium text-slate-800">{proposal.summary}</p>

      {proposal.target_activity_title && (
        <p className="mt-1 text-[11px] text-slate-500">
          Target: <span className="font-semibold text-slate-700">{proposal.target_activity_title}</span>
          {proposal.new_time ? ` → ${proposal.new_time}` : ""}
        </p>
      )}

      {candidate && (
        <div className="mt-2.5 flex gap-3 rounded-xl border border-slate-200 bg-slate-50/60 p-2.5">
          {imgUrl && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={imgUrl}
              alt={candidate.title}
              className="h-14 w-14 shrink-0 rounded-lg object-cover"
            />
          )}
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5">
              <p className="truncate text-xs font-bold text-slate-900">{candidate.title}</p>
              {candidate.verified && (
                <span className="inline-flex shrink-0 items-center gap-0.5 rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-800">
                  <ShieldCheck className="h-3 w-3" />
                  Google
                </span>
              )}
            </div>
            {(candidate.location || candidate.place_enrichment?.address) && (
              <p className="mt-0.5 flex items-center gap-1 truncate text-[11px] text-slate-500">
                <MapPin className="h-3 w-3 shrink-0" />
                {candidate.place_enrichment?.address || candidate.location}
              </p>
            )}
            <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-slate-600">
              {candidate.rating !== null && candidate.rating !== undefined && (
                <span className="inline-flex items-center gap-0.5 font-semibold text-amber-700">
                  <Star className="h-3 w-3 fill-amber-400 text-amber-400" />
                  {candidate.rating.toFixed(1)}
                </span>
              )}
              {candidate.opening_hours && (
                <span className="inline-flex items-center gap-1 truncate text-[10px] text-slate-500">
                  <Clock className="h-3 w-3 shrink-0" />
                  {candidate.opening_hours.split(";")[0]}
                </span>
              )}
            </div>
          </div>
        </div>
      )}

      {proposal.schedule_warning && (
        <div className="mt-2.5 flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11px] text-amber-800">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{proposal.schedule_warning}</span>
        </div>
      )}

      {resultMsg && (
        <div
          className={cn(
            "mt-2.5 flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium",
            status === "confirmed"
              ? "bg-emerald-100 text-emerald-900"
              : "bg-rose-50 text-rose-700"
          )}
        >
          <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
          <span>{resultMsg}</span>
        </div>
      )}

      {status === "pending" && (
        <div className="mt-3 flex items-center gap-2">
          <button
            type="button"
            onClick={handleConfirm}
            disabled={confirmMutation.isPending}
            className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-3 py-2 text-xs font-semibold text-white shadow-xs transition hover:bg-emerald-700 disabled:opacity-60"
          >
            {confirmMutation.isPending ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <span>Saving...</span>
              </>
            ) : (
              <>
                <Check className="h-3.5 w-3.5" />
                <span>Confirm &amp; Save to Trip</span>
              </>
            )}
          </button>
          <button
            type="button"
            onClick={() => setStatus("discarded")}
            disabled={confirmMutation.isPending}
            className="inline-flex items-center gap-1 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-600 transition hover:bg-slate-100"
          >
            <X className="h-3.5 w-3.5" />
            <span>Discard</span>
          </button>
        </div>
      )}
    </div>
  );
}
