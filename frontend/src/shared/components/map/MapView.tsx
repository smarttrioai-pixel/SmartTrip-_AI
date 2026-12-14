"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2 } from "lucide-react";

import {
  loadGoogleMaps,
  type GoogleMapsMap,
  type GoogleMapsMarker,
  type GoogleMapsNamespace,
  type GoogleMapsPolyline,
} from "@/shared/lib/googleMapsLoader";
import { isValidLatLon } from "@/features/itinerary/lib/mapHelpers";

export interface LatLon {
  lat: number;
  lon: number;
}

export interface MapViewProps {
  currentLocation?: LatLon | null;
  destination?: LatLon | null;
  /** GeoJSON-ordered [lon, lat] coordinates returned by /navigation/route. */
  routeCoordinates?: [number, number][] | null;
  className?: string;
}

export function MapView({
  currentLocation,
  destination,
  routeCoordinates,
  className,
}: MapViewProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const gmapsRef = useRef<GoogleMapsNamespace | null>(null);
  const mapRef = useRef<GoogleMapsMap | null>(null);
  const markersRef = useRef<GoogleMapsMarker[]>([]);
  const polylineRef = useRef<GoogleMapsPolyline | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadGoogleMaps()
      .then((gmaps) => {
        if (cancelled || !containerRef.current) return;
        gmapsRef.current = gmaps;
        const initCenter = isValidLatLon(destination?.lat, destination?.lon)
          ? { lat: destination!.lat, lng: destination!.lon }
          : isValidLatLon(currentLocation?.lat, currentLocation?.lon)
          ? { lat: currentLocation!.lat, lng: currentLocation!.lon }
          : { lat: 20, lng: 0 };

        mapRef.current = new gmaps.Map(containerRef.current, {
          center: initCenter,
          zoom: isValidLatLon(initCenter.lat, initCenter.lng) && (destination || currentLocation) ? 12 : 2,
          mapTypeControl: false,
          streetViewControl: false,
          fullscreenControl: false,
          gestureHandling: "greedy",
        });
        setLoading(false);
        setError(null);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setLoading(false);
        setError(err instanceof Error ? err.message : "Could not load Google Maps.");
      });

    return () => {
      cancelled = true;
      markersRef.current.forEach((m) => m.setMap(null));
      markersRef.current = [];
      polylineRef.current?.setMap(null);
      polylineRef.current = null;
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const gmaps = gmapsRef.current;
    const map = mapRef.current;
    if (!gmaps || !map || loading || error) return;

    markersRef.current.forEach((m) => m.setMap(null));
    markersRef.current = [];
    polylineRef.current?.setMap(null);
    polylineRef.current = null;

    const bounds = new gmaps.LatLngBounds();
    let hasBounds = false;

    if (currentLocation && isValidLatLon(currentLocation.lat, currentLocation.lon)) {
      const m = new gmaps.Marker({
        position: { lat: currentLocation.lat, lng: currentLocation.lon },
        map,
        title: "Your location",
      });
      markersRef.current.push(m);
      bounds.extend({ lat: currentLocation.lat, lng: currentLocation.lon });
      hasBounds = true;
    }

    if (destination && isValidLatLon(destination.lat, destination.lon)) {
      const m = new gmaps.Marker({
        position: { lat: destination.lat, lng: destination.lon },
        map,
        title: "Destination",
      });
      markersRef.current.push(m);
      bounds.extend({ lat: destination.lat, lng: destination.lon });
      hasBounds = true;
    }

    if (routeCoordinates && routeCoordinates.length > 1) {
      const path = routeCoordinates
        .filter((pt) => isValidLatLon(pt[1], pt[0]))
        .map(([lon, lat]) => {
          const p = { lat, lng: lon };
          bounds.extend(p);
          return p;
        });
      if (path.length > 1) {
        polylineRef.current = new gmaps.Polyline({
          path,
          geodesic: true,
          strokeColor: "#12b76a",
          strokeOpacity: 0.9,
          strokeWeight: 4,
          map,
        });
        hasBounds = true;
      }
    }

    if (hasBounds) {
      map.fitBounds(bounds, 56);
    }
  }, [currentLocation, destination, routeCoordinates, loading, error]);

  return (
    <div className={`relative ${className ?? "h-full w-full"}`}>
      <div ref={containerRef} className="h-full w-full" />
      {loading && (
        <div className="absolute inset-0 flex items-center justify-center bg-ink-50/90 dark:bg-ink-900/90">
          <div className="flex items-center gap-2 text-xs text-ink-500">
            <Loader2 className="h-4 w-4 animate-spin text-brand-600" />
            <span>Loading Google Maps…</span>
          </div>
        </div>
      )}
      {error && (
        <div className="absolute inset-0 flex items-center justify-center bg-ink-50 p-6 text-center dark:bg-ink-900">
          <div className="max-w-sm space-y-2">
            <AlertTriangle className="mx-auto h-6 w-6 text-amber-500" />
            <p className="text-xs font-medium text-ink-800 dark:text-ink-200">{error}</p>
          </div>
        </div>
      )}
    </div>
  );
}
