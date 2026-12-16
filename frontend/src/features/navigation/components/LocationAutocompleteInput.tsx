"use client";

import React, { useEffect, useRef, useState } from "react";
import { Crosshair, Loader2, MapPin, X } from "lucide-react";
import { cn } from "@/shared/lib/utils";
import type { AutocompleteSuggestion, RouteStopInput } from "@/features/navigation/data/navigationApi";
import { useLocationAutocomplete } from "@/features/navigation/hooks/useNavigation";

interface LocationAutocompleteInputProps {
  badgeText: string;
  badgeVariant?: "origin" | "stop" | "destination";
  placeholder: string;
  value: string;
  selectedPoint: RouteStopInput | null;
  onChangeText: (text: string) => void;
  onSelectPoint: (point: RouteStopInput) => void;
  onClear?: () => void;
  showCurrentLocation?: boolean;
  onUseCurrentLocation?: () => void;
  isLocating?: boolean;
  biasLat?: number;
  biasLon?: number;
}

export function LocationAutocompleteInput({
  badgeText,
  badgeVariant = "stop",
  placeholder,
  value,
  selectedPoint,
  onChangeText,
  onSelectPoint,
  onClear,
  showCurrentLocation = false,
  onUseCurrentLocation,
  isLocating = false,
  biasLat,
  biasLon,
}: LocationAutocompleteInputProps) {
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const trimmed = value.trim();
    if (!open || trimmed.length < 2 || (selectedPoint && selectedPoint.label === value)) {
      setDebouncedQuery("");
      return;
    }
    const timer = setTimeout(() => setDebouncedQuery(trimmed), 280);
    return () => clearTimeout(timer);
  }, [value, open, selectedPoint]);

  const { data: suggestions = [], isFetching } = useLocationAutocomplete(
    debouncedQuery,
    biasLat,
    biasLon
  );

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  const badgeClasses =
    badgeVariant === "origin"
      ? "bg-emerald-600 text-white"
      : badgeVariant === "destination"
      ? "bg-teal-700 text-white"
      : "bg-amber-500 text-white";

  const handleSelect = (item: AutocompleteSuggestion) => {
    onSelectPoint({
      lat: item.lat,
      lon: item.lon,
      label: item.label,
    });
    setOpen(false);
  };

  return (
    <div ref={containerRef} className="relative">
      <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50/70 px-2.5 py-2 transition focus-within:border-emerald-500 focus-within:bg-white focus-within:ring-2 focus-within:ring-emerald-500/15">
        <span
          className={cn(
            "flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-bold shadow-xs",
            badgeClasses
          )}
        >
          {badgeText}
        </span>

        <input
          type="text"
          value={value}
          onFocus={() => setOpen(true)}
          onChange={(e) => {
            onChangeText(e.target.value);
            setOpen(true);
          }}
          placeholder={placeholder}
          className="min-w-0 flex-1 bg-transparent text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none"
        />

        {isFetching && <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-emerald-600" />}

        {value && onClear && (
          <button
            type="button"
            onClick={onClear}
            title="Clear"
            className="rounded-md p-1 text-slate-400 transition hover:bg-slate-200/70 hover:text-slate-700"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}

        {showCurrentLocation && onUseCurrentLocation && (
          <button
            type="button"
            onClick={onUseCurrentLocation}
            disabled={isLocating}
            title="Use current GPS location"
            className="flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2 py-1 text-[11px] font-medium text-emerald-700 transition hover:bg-emerald-100 disabled:opacity-50"
          >
            {isLocating ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <Crosshair className="h-3 w-3" />
            )}
            <span className="hidden sm:inline">Current</span>
          </button>
        )}
      </div>

      {open && debouncedQuery.length >= 2 && (suggestions.length > 0 || isFetching) && (
        <div className="absolute left-0 right-0 top-full z-40 mt-1.5 max-h-60 overflow-y-auto rounded-xl border border-slate-200 bg-white p-1 shadow-lg">
          {isFetching && suggestions.length === 0 ? (
            <div className="flex items-center gap-2 px-3 py-2.5 text-xs text-slate-500">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-emerald-600" />
              Searching locations...
            </div>
          ) : (
            suggestions.map((item) => (
              <button
                key={`${item.place_id}-${item.lat}-${item.lon}`}
                type="button"
                onClick={() => handleSelect(item)}
                className="flex w-full items-start gap-2.5 rounded-lg px-2.5 py-2 text-left transition hover:bg-emerald-50/70"
              >
                <MapPin className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium text-slate-900">{item.label}</p>
                  {item.secondary_text && (
                    <p className="truncate text-xs text-slate-500">{item.secondary_text}</p>
                  )}
                </div>
                <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-500">
                  {item.source === "google_places" ? "Google" : "OSM"}
                </span>
              </button>
            ))
          )}
        </div>
      )}
    </div>
  );
}
