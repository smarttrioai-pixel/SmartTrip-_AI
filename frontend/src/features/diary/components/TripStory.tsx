import React from "react";
import { BookOpen, Sparkles } from "lucide-react";
import type { TripStory as TripStoryType } from "../domain/types";

interface TripStoryProps {
  tripId: string;
  story: TripStoryType | null;
  onGenerate: () => void;
  isGenerating?: boolean;
}

export function TripStory({ story, onGenerate, isGenerating }: TripStoryProps) {
  const storyText = story?.story || story?.content || "";

  return (
    <div className="mt-6 rounded-2xl border border-emerald-200 bg-gradient-to-br from-emerald-700 to-teal-800 p-6 text-white shadow-md">
      <div className="flex flex-col justify-between gap-4 border-b border-white/20 pb-4 sm:flex-row sm:items-center">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white/15">
            <BookOpen className="h-5 w-5 text-white" />
          </div>
          <div>
            <h2 className="text-lg font-bold">
              {story?.title || "Trip Summary Story"}
            </h2>
            <p className="text-xs text-emerald-100">
              AI-woven narrative built only from your recorded diary memories
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={onGenerate}
          disabled={isGenerating}
          className="inline-flex items-center gap-1.5 rounded-xl bg-white px-3.5 py-2 text-xs font-semibold text-emerald-800 shadow-xs transition hover:bg-emerald-50 disabled:opacity-60"
        >
          <Sparkles className="h-3.5 w-3.5" />
          <span>{isGenerating ? "Generating..." : storyText ? "Regenerate Story" : "Generate Trip Story"}</span>
        </button>
      </div>

      {storyText ? (
        <p className="mt-4 whitespace-pre-wrap text-sm leading-relaxed text-emerald-50">
          {storyText}
        </p>
      ) : (
        <p className="mt-4 text-xs text-emerald-100">
          Turn your entries above into a cohesive travel chronicle ready to read or export in your PDF.
        </p>
      )}
    </div>
  );
}
