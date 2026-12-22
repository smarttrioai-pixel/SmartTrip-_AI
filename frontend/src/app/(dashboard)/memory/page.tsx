"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Brain, Check, ChevronDown, ChevronUp, Edit3, Plus, Trash2, X } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { FeatureWeightBar } from "@/features/memory/components/FeatureWeightBar";
import { InferredPreferenceCard } from "@/features/memory/components/InferredPreferenceCard";
import {
  useDeletePreference,
  useMemoryInsights,
  useSavePreference,
  useUpdatePreference,
} from "@/features/memory/hooks/useMemory";
import { Button } from "@/shared/components/ui/button";
import { Input } from "@/shared/components/ui/input";
import { PageHeader } from "@/shared/components/ui/page-header";

const addPreferenceSchema = z.object({ text: z.string().min(2, "Tell us a bit more") });
type AddPreferenceValues = z.infer<typeof addPreferenceSchema>;

export default function MemoryPage() {
  const { data: insights, isLoading, isError, refetch } = useMemoryInsights();
  const savePreference = useSavePreference();
  const updatePreference = useUpdatePreference();
  const deletePreference = useDeletePreference();

  const [editingPrefId, setEditingPrefId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState("");
  const [showAdvancedWeights, setShowAdvancedWeights] = useState(false);

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<AddPreferenceValues>({ resolver: zodResolver(addPreferenceSchema) });

  const onSubmit = (values: AddPreferenceValues) =>
    savePreference.mutate(values.text, { onSuccess: () => reset() });

  const activeWeights = insights
    ? Object.entries(insights.featureWeights).filter(([, v]) => Math.abs(v) > 0.05)
    : [];
  const allWeights = insights ? Object.entries(insights.featureWeights) : [];

  return (
    <div className="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8">
      <PageHeader
        title="Cognitive Memory (SCIF)"
        subtitle="These learned patterns and explicit interests shape your itineraries. Edit, add, or reject anything anytime."
        icon={<Brain className="h-6 w-6 text-brand-500" aria-hidden="true" />}
      />

      {isLoading && (
        <div className="mt-8 space-y-4">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-24 animate-pulse rounded-2xl bg-white dark:bg-ink-800" />
          ))}
        </div>
      )}

      {isError && (
        <div className="mt-8 flex items-center justify-between rounded-2xl border border-sunset-500/30 bg-sunset-50 p-4 text-sm text-sunset-600">
          <span>Unable to load cognitive memory insights.</span>
          <Button variant="outline" size="sm" onClick={() => void refetch()}>
            Retry
          </Button>
        </div>
      )}

      {insights && (
        <div className="mt-8 flex flex-col gap-8">
          <section>
            <h2 className="mb-3 font-display text-lg font-semibold text-ink-900 dark:text-white">
              Learned tendencies
            </h2>
            {activeWeights.length === 0 ? (
              <p className="rounded-2xl border border-dashed border-ink-200 bg-white p-6 text-center text-sm text-ink-400 dark:border-ink-700 dark:bg-ink-800">
                Not enough activity yet — accept, reject, or save trips and SCIF tendencies will populate here.
              </p>
            ) : (
              <div className="flex flex-col gap-3 rounded-2xl border border-ink-100 bg-white p-5 shadow-card dark:border-ink-700 dark:bg-ink-800">
                {activeWeights.map(([feature, value]) => (
                  <FeatureWeightBar key={feature} feature={feature} value={value} />
                ))}
              </div>
            )}
          </section>

          <section>
            <h2 className="mb-3 font-display text-lg font-semibold text-ink-900 dark:text-white">
              Inferred preferences
            </h2>
            {insights.inferredPreferences.length === 0 ? (
              <p className="rounded-2xl border border-dashed border-ink-200 bg-white p-6 text-center text-sm text-ink-400 dark:border-ink-700 dark:bg-ink-800">
                No confident patterns yet — these appear after enough consistent trip activity.
              </p>
            ) : (
              <div className="flex flex-col gap-2">
                {insights.inferredPreferences.map((inference) => (
                  <InferredPreferenceCard key={inference.id} inference={inference} />
                ))}
              </div>
            )}
          </section>

          <section>
            <h2 className="mb-3 font-display text-lg font-semibold text-ink-900 dark:text-white">
              Saved preferences
            </h2>
            <form onSubmit={handleSubmit(onSubmit)} className="mb-4 flex gap-2" noValidate>
              <div className="flex-1">
                <Input
                  label=""
                  placeholder="e.g. I love quiet beach towns over big cities"
                  error={errors.text?.message}
                  {...register("text")}
                />
              </div>
              <Button type="submit" isLoading={savePreference.isPending}>
                <Plus className="h-4 w-4" /> Add
              </Button>
            </form>

            {insights.preferences.length === 0 ? (
              <p className="rounded-2xl border border-dashed border-ink-200 bg-white p-6 text-center text-sm text-ink-400 dark:border-ink-700 dark:bg-ink-800">
                No saved preferences yet.
              </p>
            ) : (
              <ul className="flex flex-col gap-2">
                {insights.preferences.map((pref) => (
                  <li
                    key={pref.id}
                    className="flex items-center justify-between gap-3 rounded-xl border border-ink-100 bg-white px-4 py-3 text-sm text-ink-900 dark:border-ink-700 dark:bg-ink-800 dark:text-white"
                  >
                    {editingPrefId === pref.id ? (
                      <div className="flex flex-1 items-center gap-2">
                        <input
                          type="text"
                          value={editingText}
                          onChange={(e) => setEditingText(e.target.value)}
                          className="h-8 flex-1 rounded-lg border border-brand-400 bg-white px-2.5 text-sm outline-none dark:bg-ink-900"
                        />
                        <button
                          type="button"
                          disabled={updatePreference.isPending || editingText.trim().length < 2}
                          onClick={() =>
                            updatePreference.mutate(
                              { preferenceId: pref.id, sourceText: editingText.trim() },
                              { onSuccess: () => setEditingPrefId(null) }
                            )
                          }
                          aria-label="Save preference"
                          className="rounded-lg bg-brand-500 p-1.5 text-white hover:bg-brand-600 disabled:opacity-50"
                        >
                          <Check className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setEditingPrefId(null)}
                          aria-label="Cancel edit"
                          className="rounded-lg border border-ink-200 p-1.5 text-ink-500 hover:bg-ink-50"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ) : (
                      <>
                        <div className="min-w-0 flex-1">
                          <p className="truncate font-medium">{pref.sourceText}</p>
                          <p className="text-[11px] text-ink-400">
                            Source: {pref.sourceType.replace(/_/g, " ")}
                          </p>
                        </div>
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => {
                              setEditingPrefId(pref.id);
                              setEditingText(pref.sourceText);
                            }}
                            aria-label="Edit preference"
                            className="rounded-lg p-1.5 text-ink-400 hover:bg-ink-50 hover:text-ink-800 dark:hover:bg-ink-700"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            disabled={deletePreference.isPending}
                            onClick={() => deletePreference.mutate(pref.id)}
                            aria-label="Remove preference"
                            className="rounded-lg p-1.5 text-ink-400 hover:bg-sunset-50 hover:text-sunset-600"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* Advanced Technical Inspection */}
          <section className="rounded-2xl border border-ink-100 bg-white dark:border-ink-700 dark:bg-ink-800">
            <button
              type="button"
              onClick={() => setShowAdvancedWeights((prev) => !prev)}
              className="flex w-full items-center justify-between px-5 py-3.5 text-left text-xs font-semibold text-ink-600 dark:text-ink-300"
            >
              <span>Advanced: Raw Behavioral Feature Weights (SCIF)</span>
              {showAdvancedWeights ? (
                <ChevronUp className="h-4 w-4" />
              ) : (
                <ChevronDown className="h-4 w-4" />
              )}
            </button>
            {showAdvancedWeights && (
              <div className="border-t border-ink-100 px-5 py-3 dark:border-ink-700">
                <div className="grid gap-2 sm:grid-cols-2">
                  {allWeights.map(([key, val]) => (
                    <div
                      key={key}
                      className="flex items-center justify-between rounded-xl bg-ink-50 px-3 py-2 font-mono text-xs dark:bg-ink-900"
                    >
                      <span className="text-ink-600 dark:text-ink-300">{key}</span>
                      <span className="font-semibold text-brand-700 dark:text-brand-300">
                        {typeof val === "number" ? val.toFixed(4) : String(val)}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
