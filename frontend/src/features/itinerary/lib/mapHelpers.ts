import type { Activity } from "@/features/itinerary/domain/types";
import type { PlaceEnrichment } from "@/features/places/domain/types";

export interface MapStop {
  key: string;
  order: number;
  title: string;
  time: string;
  lat: number;
  lon: number;
  isMeal: boolean;
  category?: string | null;
  rating?: number | null;
  verificationBadge?: string | null;
  address?: string | null;
}

export interface GeoCenter {
  lat: number;
  lon: number;
}

export function isValidLatLon(lat: unknown, lon: unknown): lat is number {
  return (
    typeof lat === "number" &&
    typeof lon === "number" &&
    Number.isFinite(lat) &&
    Number.isFinite(lon) &&
    lat >= -90 &&
    lat <= 90 &&
    lon >= -180 &&
    lon <= 180 &&
    (Math.abs(lat) >= 0.001 || Math.abs(lon) >= 0.001)
  );
}

export function haversineKm(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const toRad = (d: number) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 6371 * 2 * Math.asin(Math.sqrt(Math.min(1, a)));
}

/**
 * Prevents foreign-continent / mismatched geocodes (e.g. an India coordinate
 * appearing inside a Tokyo itinerary) from warping map bounds.
 */
export function isWithinDestinationCorridor(
  lat: number,
  lon: number,
  destCenter: GeoCenter | null,
  maxDistanceKm = 350
): boolean {
  if (!destCenter || !isValidLatLon(destCenter.lat, destCenter.lon)) return true;
  return haversineKm(lat, lon, destCenter.lat, destCenter.lon) <= maxDistanceKm;
}

export function extractDayStops(
  dayNumber: number,
  activities: Activity[],
  enrichedPlaces?: Record<number, PlaceEnrichment | undefined>,
  dayOffset = 0,
  destCenter: GeoCenter | null = null
): MapStop[] {
  const out: MapStop[] = [];
  activities.forEach((act, idx) => {
    const inline = act.placeEnrichment;
    const ext =
      inline?.found && inline.source === "google"
        ? undefined
        : enrichedPlaces?.[dayOffset + idx];
    const lat = ext?.lat ?? inline?.lat ?? null;
    const lon = ext?.lon ?? inline?.lon ?? null;

    if (!isValidLatLon(lat, lon)) return;
    const latNum = lat as number;
    const lonNum = lon as number;
    if (!isWithinDestinationCorridor(latNum, lonNum, destCenter)) return;

    const key = act.id ? `${dayNumber}:${act.id}` : `${dayNumber}:idx-${idx}`;
    const verBadge =
      ext?.verification?.verificationBadge ??
      act.verification?.verificationBadge ??
      inline?.verification?.verificationBadge ??
      (act.verified ? "Google Places Verified" : null);

    out.push({
      key,
      order: idx + 1,
      title: ext?.matchedPlaceName ?? inline?.matchedPlaceName ?? act.title,
      time:
        act.arrivalTime && act.departureTime
          ? `${act.arrivalTime} – ${act.departureTime}`
          : act.time,
      lat: latNum,
      lon: lonNum,
      isMeal: (act.category || "").toLowerCase() === "meal",
      category: act.displayCategory ?? act.category,
      rating: ext?.rating ?? act.rating ?? inline?.rating ?? null,
      verificationBadge: verBadge,
      address: ext?.address ?? inline?.address ?? act.location,
    });
  });
  return out;
}

export function buildNumberedPinSvgUrl(
  order: number,
  isMeal: boolean,
  isSelected: boolean
): string {
  const size = isSelected ? 40 : 32;
  const cx = size / 2;
  const fill = isMeal ? "#d97706" : "#0e9558";
  const ring = isSelected ? "#15181c" : "#ffffff";
  const ringWidth = isSelected ? 3 : 2.5;
  const fontSize = isSelected ? 13 : 11;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">
    ${isSelected ? `<circle cx="${cx}" cy="${cx}" r="${cx - 1}" fill="${fill}" fill-opacity="0.22"/>` : ""}
    <circle cx="${cx}" cy="${cx}" r="${cx - 4}" fill="${fill}" stroke="${ring}" stroke-width="${ringWidth}"/>
    <text x="${cx}" y="${cx + fontSize * 0.36}" text-anchor="middle" fill="#ffffff" font-family="system-ui, -apple-system, sans-serif" font-size="${fontSize}" font-weight="700">${order}</text>
  </svg>`;
  return `data:image/svg+xml;charset=UTF-8,${encodeURIComponent(svg)}`;
}
