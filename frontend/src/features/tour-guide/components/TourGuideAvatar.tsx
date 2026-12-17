"use client";

import Image from "next/image";
import { Pause, Play, Volume2, VolumeX, Camera, Mic } from "lucide-react";

import type { TourGuideExpression } from "@/features/tour-guide/domain/types";
import { Button } from "@/shared/components/ui/button";

interface TourGuideAvatarProps {
  destination?: string;
  subtitle: string;
  isSpeaking: boolean;
  isPaused: boolean;
  isListening?: boolean;
  isGreeting?: boolean;
  onPlay?: () => void;
  onTogglePause: () => void;
  onStopSpeech: () => void;
  onOpenCamera: () => void;
}

const STATE_META: Record<
  TourGuideExpression,
  { label: string; dotClass: string; badgeClass: string }
> = {
  greeting: {
    label: "Greeting",
    dotClass: "bg-brand-500",
    badgeClass:
      "border-brand-200 bg-brand-50 text-brand-700 dark:border-brand-800 dark:bg-brand-900/30 dark:text-brand-300",
  },
  speaking: {
    label: "Speaking",
    dotClass: "bg-brand-500 animate-ping",
    badgeClass:
      "border-brand-300 bg-brand-50 text-brand-700 dark:border-brand-700 dark:bg-brand-900/40 dark:text-brand-300",
  },
  listening: {
    label: "Listening",
    dotClass: "bg-brand-500 animate-pulse",
    badgeClass:
      "border-brand-200 bg-brand-50 text-brand-700 dark:border-brand-800 dark:bg-brand-900/30 dark:text-brand-300",
  },
  idle: {
    label: "Idle",
    dotClass: "bg-ink-400",
    badgeClass:
      "border-ink-200 bg-ink-50 text-ink-600 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-300",
  },
};

export function TourGuideAvatar({
  destination,
  subtitle,
  isSpeaking,
  isPaused,
  isListening = false,
  isGreeting = false,
  onPlay,
  onTogglePause,
  onStopSpeech,
  onOpenCamera,
}: TourGuideAvatarProps) {
  const expression: TourGuideExpression =
    isSpeaking && !isPaused
      ? "speaking"
      : isListening
        ? "listening"
        : isGreeting && !isPaused
          ? "greeting"
          : "idle";

  const stateMeta = STATE_META[expression];
  const isAudioActive = isSpeaking || isPaused;
  const canStartAudio = Boolean(onPlay && subtitle.trim().length > 0);

  const handlePrimaryAudioAction = () => {
    if (isAudioActive) {
      onTogglePause();
    } else if (canStartAudio) {
      onPlay?.();
    }
  };

  return (
    <div className="flex flex-col overflow-hidden rounded-2xl border border-ink-100 bg-white shadow-card dark:border-ink-700 dark:bg-ink-900">
      {/* Open studio stage — transparent character without any rectangular backdrop */}
      <div className="relative flex flex-col items-center justify-end bg-gradient-to-b from-brand-50/45 via-white to-white pt-14 px-4 dark:from-ink-900 dark:via-ink-900 dark:to-ink-950 min-h-[290px] sm:min-h-[330px]">
        {/* Top bar (cleared above avatar head via pt-14) */}
        <div className="absolute top-3.5 left-4 right-4 z-10 flex items-center justify-between gap-2">
          <div
            className={`inline-flex items-center gap-2 rounded-full border px-2.5 py-1 text-xs font-medium ${stateMeta.badgeClass}`}
            data-guide-state={expression}
          >
            <span className="relative flex h-2 w-2">
              <span className={`absolute inline-flex h-full w-full rounded-full ${stateMeta.dotClass}`} />
              <span
                className={`relative inline-flex h-2 w-2 rounded-full ${
                  expression === "idle" ? "bg-ink-400" : "bg-brand-600"
                }`}
              />
            </span>
            <span>{isPaused ? "Paused · Idle" : stateMeta.label}</span>
          </div>

          <Button
            variant="outline"
            size="sm"
            onClick={onOpenCamera}
            className="border-ink-200 bg-white/90 text-ink-700 hover:bg-brand-50 hover:text-brand-700 hover:border-brand-200 dark:border-ink-700 dark:bg-ink-800/90 dark:text-ink-100"
          >
            <Camera className="h-3.5 w-3.5" />
            Identify
          </Button>
        </div>

        {/* Soft circular ambient aura behind torso (not a rectangular card) */}
        <div
          aria-hidden="true"
          className={`pointer-events-none absolute bottom-4 h-56 w-56 sm:h-64 sm:w-64 rounded-full blur-3xl transition-opacity duration-300 ${
            expression === "speaking" || expression === "listening"
              ? "bg-brand-100/80 dark:bg-brand-900/30 opacity-100"
              : "bg-brand-100/50 dark:bg-brand-900/20 opacity-75"
          }`}
        />

        {/* Character asset preserving natural 634x800 proportions */}
        <div
          className={`relative z-0 w-52 sm:w-60 lg:w-[256px] aspect-[634/800] select-none avatar-state-${expression}`}
        >
          <Image
            src="/avatar/tour-guide-idle.webp"
            alt={`AI Tour Guide${destination ? ` for ${destination}` : ""}`}
            fill
            priority
            sizes="(max-width: 640px) 208px, 256px"
            className="object-contain object-bottom drop-shadow-[0_14px_22px_rgba(11,122,72,0.16)]"
          />
          <Image
            src="/avatar/tour-guide-speaking.webp"
            alt=""
            aria-hidden="true"
            fill
            priority
            sizes="(max-width: 640px) 208px, 256px"
            className={`object-contain object-bottom drop-shadow-[0_14px_22px_rgba(11,122,72,0.16)] transition-opacity duration-150 ${
              expression === "speaking" ? "opacity-100" : "opacity-0"
            }`}
          />
        </div>
      </div>

      {/* Dedicated non-overlapping narration & audio playback bar */}
      <div className="border-t border-ink-100 bg-white p-4 dark:border-ink-700 dark:bg-ink-900">
        <p className="text-sm text-ink-800 dark:text-ink-100 leading-relaxed min-h-[2.75rem]">
          {subtitle || "Your guide is ready. Press Listen or tap 'Yes, let's start' to begin Day 1."}
        </p>

        <div className="mt-3 flex items-center gap-2.5">
          <Button
            type="button"
            size="sm"
            onClick={handlePrimaryAudioAction}
            disabled={!isAudioActive && !canStartAudio}
            className="bg-brand-600 text-white hover:bg-brand-700 disabled:opacity-40"
            aria-label={
              isSpeaking && !isPaused
                ? "Pause narration"
                : isPaused
                  ? "Resume narration"
                  : "Play narration"
            }
          >
            {isSpeaking && !isPaused ? (
              <>
                <Pause className="h-3.5 w-3.5" />
                Pause
              </>
            ) : isPaused ? (
              <>
                <Play className="h-3.5 w-3.5" />
                Resume
              </>
            ) : (
              <>
                <Play className="h-3.5 w-3.5" />
                Listen
              </>
            )}
          </Button>

          <button
            type="button"
            onClick={() => onStopSpeech()}
            disabled={!isAudioActive}
            className="rounded-xl border border-ink-200 p-2 text-ink-600 hover:bg-ink-50 disabled:opacity-40 dark:border-ink-700 dark:text-ink-300 dark:hover:bg-ink-800"
            aria-label="Stop speech"
          >
            <VolumeX className="h-4 w-4" />
          </button>

          <div className="flex-1 flex items-center gap-1 px-2 min-w-0">
            {expression === "speaking" ? (
              Array.from({ length: 12 }).map((_, i) => (
                <span
                  key={i}
                  className="w-1 rounded-full bg-brand-500 animate-pulse"
                  style={{
                    height: `${8 + (i % 4) * 4}px`,
                    animationDelay: `${i * 0.08}s`,
                  }}
                />
              ))
            ) : expression === "listening" ? (
              <span className="inline-flex items-center gap-1.5 text-xs text-brand-700 dark:text-brand-300 truncate">
                <Mic className="h-3.5 w-3.5 shrink-0" />
                Listening to your question…
              </span>
            ) : (
              <span className="text-xs text-ink-400 truncate">
                {isPaused ? "Narration paused" : destination ? `Ready to guide · ${destination}` : "Ready"}
              </span>
            )}
          </div>

          <Volume2
            className={`h-4 w-4 shrink-0 ${
              expression === "speaking" ? "text-brand-600" : "text-ink-400"
            }`}
            aria-hidden="true"
          />
        </div>
      </div>
    </div>
  );
}
