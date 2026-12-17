"use client";

import React, { useState } from "react";
import { Image as ImageIcon, X } from "lucide-react";

import { resolveBackendAssetUrl } from "@/core/api/apiClient";
import type { DiaryPhoto } from "../domain/types";

interface DiaryPhotoGridProps {
  photos: DiaryPhoto[];
  onRemove?: (index: number) => void;
}

export function DiaryPhotoGrid({ photos, onRemove }: DiaryPhotoGridProps) {
  const [lightboxUrl, setLightboxUrl] = useState<string | null>(null);

  if (!photos || photos.length === 0) return null;

  return (
    <>
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 md:grid-cols-4">
        {photos.map((photo, index) => {
          const resolvedUrl = resolveBackendAssetUrl(photo.url);
          const src = resolvedUrl || (photo.image_b64 ? `data:image/jpeg;base64,${photo.image_b64}` : null);
          return (
            <div
              key={`${photo.photo_id || index}`}
              className="group relative aspect-square overflow-hidden rounded-xl border border-slate-200 bg-slate-100"
            >
              {src ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={src}
                  alt={photo.gemini_description || photo.caption || "Travel photo"}
                  onClick={() => setLightboxUrl(src)}
                  className="h-full w-full cursor-pointer object-cover transition duration-200 group-hover:scale-105"
                />
              ) : (
                <div className="flex h-full w-full flex-col items-center justify-center p-2 text-center text-slate-400">
                  <ImageIcon className="mb-1 h-5 w-5 opacity-60" />
                  <span className="line-clamp-2 text-[10px]">
                    {photo.gemini_description || "Photo unavailable"}
                  </span>
                </div>
              )}

              {onRemove && (
                <button
                  type="button"
                  onClick={() => onRemove(index)}
                  aria-label="Remove photo"
                  className="absolute right-1.5 top-1.5 rounded-full bg-slate-900/75 p-1 text-white opacity-90 transition hover:bg-rose-600"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>
          );
        })}
      </div>

      {lightboxUrl && (
        <div
          onClick={() => setLightboxUrl(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-xs"
        >
          <button
            type="button"
            onClick={() => setLightboxUrl(null)}
            className="absolute right-4 top-4 rounded-full bg-white/15 p-2 text-white hover:bg-white/25"
          >
            <X className="h-5 w-5" />
          </button>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={lightboxUrl}
            alt="Full preview"
            className="max-h-[88vh] max-w-[92vw] rounded-2xl object-contain shadow-2xl"
          />
        </div>
      )}
    </>
  );
}
