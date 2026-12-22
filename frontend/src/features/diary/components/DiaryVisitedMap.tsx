"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { Loader2, MapPin } from "lucide-react";

import type { DiaryEntry as DiaryEntryType } from "@/features/diary/domain/types";
import { navigationApi } from "@/features/navigation/data/navigationApi";
import { loadGoogleMaps, type GoogleMapsInfoWindow, type GoogleMapsMap, type GoogleMapsMarker } from "@/shared/lib/googleMapsLoader";

interface DiaryVisitedMapProps {
  entries: DiaryEntryType[];
  destination: string;
}

interface ResolvedVisitPin {
  key: string;
  title: string;
  placeName: string;
  date: string;
  mood?: string | null;
  rating?: number | null;
  lat: number;
  lon: number;
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function DiaryVisitedMap({ entries, destination }: DiaryVisitedMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<GoogleMapsMap | null>(null);
  const markersRef = useRef<GoogleMapsMarker[]>([]);
  const infoRef = useRef<GoogleMapsInfoWindow | null>(null);
  const geocodeCacheRef = useRef<Map<string, { lat: number; lon: number } | null>>(new Map());

  const [pins, setPins] = useState<ResolvedVisitPin[]>([]);
  const [resolving, setResolving] = useState(false);
  const [mapError, setMapError] = useState<string | null>(null);

  const placeCandidates = useMemo(() => {
    const seen = new Set<string>();
    const list: DiaryEntryType[] = [];
    for (const entry of entries) {
      const place = (entry.place_name || entry.places_visited?.[0] || "").trim();
      if (!place) continue;
      const key = `${place.toLowerCase()}::${entry.date}`;
      if (seen.has(key)) continue;
      seen.add(key);
      list.push(entry);
    }
    return list;
  }, [entries]);

  useEffect(() => {
    let cancelled = false;
    if (placeCandidates.length === 0) {
      setPins([]);
      setResolving(false);
      return;
    }

    async function resolveCoordinates() {
      setResolving(true);
      const nextPins: ResolvedVisitPin[] = [];

      for (const entry of placeCandidates.slice(0, 15)) {
        const placeName = (entry.place_name || entry.places_visited?.[0] || "").trim();
        if (!placeName) continue;

        if (
          typeof entry.lat === "number" &&
          typeof entry.lon === "number" &&
          Number.isFinite(entry.lat) &&
          Number.isFinite(entry.lon)
        ) {
          nextPins.push({
            key: entry.id,
            title: entry.title,
            placeName,
            date: entry.date,
            mood: entry.mood,
            rating: entry.rating,
            lat: entry.lat,
            lon: entry.lon,
          });
          continue;
        }

        const cacheKey = `${placeName.toLowerCase()}__${destination.toLowerCase()}`;
        let coords = geocodeCacheRef.current.get(cacheKey);
        if (coords === undefined) {
          try {
            const query = destination && !placeName.toLowerCase().includes(destination.toLowerCase())
              ? `${placeName}, ${destination}`
              : placeName;
            const res = await navigationApi.geocode(query);
            coords = { lat: res.lat, lon: res.lon };
          } catch {
            coords = null;
          }
          geocodeCacheRef.current.set(cacheKey, coords);
        }

        if (coords) {
          nextPins.push({
            key: entry.id,
            title: entry.title,
            placeName,
            date: entry.date,
            mood: entry.mood,
            rating: entry.rating,
            lat: coords.lat,
            lon: coords.lon,
          });
        }
      }

      if (!cancelled) {
        setPins(nextPins);
        setResolving(false);
      }
    }

    void resolveCoordinates();
    return () => {
      cancelled = true;
    };
  }, [placeCandidates, destination]);

  useEffect(() => {
    let cancelled = false;
    if (!containerRef.current || pins.length === 0) return;

    async function renderMap() {
      try {
        setMapError(null);
        const maps = await loadGoogleMaps();
        if (cancelled || !containerRef.current) return;

        if (!mapRef.current) {
          mapRef.current = new maps.Map(containerRef.current, {
            center: { lat: pins[0]!.lat, lng: pins[0]!.lon },
            zoom: 12,
            mapTypeControl: false,
            streetViewControl: false,
            fullscreenControl: true,
          });
        }

        if (!infoRef.current) {
          infoRef.current = new maps.InfoWindow({ maxWidth: 240 });
        }

        markersRef.current.forEach((m) => m.setMap(null));
        markersRef.current = [];

        const bounds = new maps.LatLngBounds();
        pins.forEach((pin, idx) => {
          const position = { lat: pin.lat, lng: pin.lon };
          bounds.extend(position);

          const marker = new maps.Marker({
            position,
            map: mapRef.current!,
            title: pin.placeName,
            zIndex: idx + 1,
          });

          marker.addListener("click", () => {
            if (!mapRef.current || !infoRef.current) return;
            const metaParts = [pin.date, pin.mood ? `Mood: ${pin.mood}` : null, pin.rating ? `Rating: ${pin.rating}/5` : null]
              .filter(Boolean)
              .join(" · ");
            infoRef.current.setContent(
              `<div style="font-family:Inter,sans-serif;padding:2px 4px;">
                <div style="font-weight:700;font-size:13px;color:#0f172a;">${escapeHtml(pin.title)}</div>
                <div style="font-size:12px;color:#059669;margin-top:2px;">${escapeHtml(pin.placeName)}</div>
                ${metaParts ? `<div style="font-size:11px;color:#64748b;margin-top:3px;">${escapeHtml(metaParts)}</div>` : ""}
              </div>`
            );
            infoRef.current.open({ map: mapRef.current, anchor: marker });
          });

          markersRef.current.push(marker);
        });

        if (pins.length === 1) {
          mapRef.current.setCenter({ lat: pins[0]!.lat, lng: pins[0]!.lon });
          mapRef.current.setZoom(14);
        } else {
          mapRef.current.fitBounds(bounds, 48);
        }
      } catch (err) {
        if (!cancelled) {
          setMapError(err instanceof Error ? err.message : "Could not load Google Maps.");
        }
      }
    }

    void renderMap();
    return () => {
      cancelled = true;
    };
  }, [pins]);

  if (placeCandidates.length === 0) return null;

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <MapPin className="h-4 w-4 text-emerald-600" />
          <h2 className="text-sm font-bold text-slate-900">Visited Places Map</h2>
          <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
            {pins.length} mapped
          </span>
        </div>
        {resolving && (
          <span className="inline-flex items-center gap-1.5 text-xs text-slate-500">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-emerald-600" />
            Locating visited places...
          </span>
        )}
      </div>

      {mapError ? (
        <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-800">
          {mapError}
        </div>
      ) : pins.length === 0 && !resolving ? (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs text-slate-500">
          No geocoded coordinates available for the logged place names yet.
        </div>
      ) : (
        <div
          ref={containerRef}
          className="h-64 w-full overflow-hidden rounded-xl border border-slate-200 bg-slate-100"
        />
      )}
    </section>
  );
}
