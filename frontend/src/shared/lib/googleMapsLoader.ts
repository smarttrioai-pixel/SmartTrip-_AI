/**
 * Lazy-loaded singleton loader for Google Maps JavaScript API.
 *
 * Security & Billing:
 * - Reads ONLY the frontend-restricted NEXT_PUBLIC_GOOGLE_MAPS_API_KEY.
 * - Never touches server-side GOOGLE_PLACES_API_KEY or GOOGLE_ROUTES_API_KEY.
 * - Loads the script at most once per browser session (safe across day switches & re-renders).
 */

export interface GoogleMapsLatLngLiteral {
  lat: number;
  lng: number;
}

export interface GoogleMapsLatLngBounds {
  extend(point: GoogleMapsLatLngLiteral): void;
}

export interface GoogleMapsInfoWindow {
  setContent(html: string): void;
  open(options: { map: GoogleMapsMap; anchor?: GoogleMapsMarker }): void;
  close(): void;
}

export interface GoogleMapsMarker {
  setPosition(pos: GoogleMapsLatLngLiteral): void;
  setIcon(icon: {
    url: string;
    scaledSize?: unknown;
    anchor?: unknown;
  }): void;
  setZIndex(zIndex: number): void;
  setTitle(title: string): void;
  setMap(map: GoogleMapsMap | null): void;
  addListener(event: string, handler: () => void): void;
  getPosition(): { lat(): number; lng(): number } | null;
}

export interface GoogleMapsPolyline {
  setPath(path: GoogleMapsLatLngLiteral[]): void;
  setMap(map: GoogleMapsMap | null): void;
}

export interface GoogleMapsMap {
  setCenter(center: GoogleMapsLatLngLiteral): void;
  panTo(center: GoogleMapsLatLngLiteral): void;
  setZoom(zoom: number): void;
  getZoom(): number | undefined;
  fitBounds(bounds: GoogleMapsLatLngBounds, padding?: number | { top?: number; right?: number; bottom?: number; left?: number }): void;
  addListener(event: string, handler: () => void): void;
}

export interface GoogleMapsNamespace {
  Map: new (
    el: HTMLElement,
    opts: {
      center: GoogleMapsLatLngLiteral;
      zoom: number;
      mapTypeControl?: boolean;
      streetViewControl?: boolean;
      fullscreenControl?: boolean;
      zoomControl?: boolean;
      gestureHandling?: string;
      clickableIcons?: boolean;
      styles?: unknown[];
    }
  ) => GoogleMapsMap;
  Marker: new (opts: {
    position: GoogleMapsLatLngLiteral;
    map?: GoogleMapsMap;
    title?: string;
    icon?: unknown;
    zIndex?: number;
  }) => GoogleMapsMarker;
  Polyline: new (opts: {
    path: GoogleMapsLatLngLiteral[];
    geodesic?: boolean;
    strokeColor?: string;
    strokeOpacity?: number;
    strokeWeight?: number;
    map?: GoogleMapsMap;
  }) => GoogleMapsPolyline;
  InfoWindow: new (opts?: { maxWidth?: number }) => GoogleMapsInfoWindow;
  LatLngBounds: new () => GoogleMapsLatLngBounds;
  Size: new (width: number, height: number) => unknown;
  Point: new (x: number, y: number) => unknown;
  event: {
    trigger(instance: unknown, eventName: string): void;
  };
}

declare global {
  interface Window {
    google?: { maps?: GoogleMapsNamespace };
    gm_authFailure?: () => void;
    __smarttripGoogleMapsPromise?: Promise<GoogleMapsNamespace>;
  }
}

const SCRIPT_ID = "smarttrip-google-maps-js";
const LOAD_TIMEOUT_MS = 12000;

export function getGoogleMapsFrontendKey(): string {
  return (process.env.NEXT_PUBLIC_GOOGLE_MAPS_API_KEY ?? "").trim();
}

export function loadGoogleMaps(): Promise<GoogleMapsNamespace> {
  if (typeof window === "undefined") {
    return Promise.reject(new Error("Google Maps can only load in the browser."));
  }

  if (window.google?.maps?.Map) {
    return Promise.resolve(window.google.maps);
  }

  if (window.__smarttripGoogleMapsPromise) {
    return window.__smarttripGoogleMapsPromise;
  }

  const apiKey = getGoogleMapsFrontendKey();
  if (!apiKey) {
    return Promise.reject(
      new Error(
        "Google Maps API key not configured (NEXT_PUBLIC_GOOGLE_MAPS_API_KEY)."
      )
    );
  }

  const promise = new Promise<GoogleMapsNamespace>((resolve, reject) => {
    let settled = false;
    const finishErr = (msg: string) => {
      if (settled) return;
      settled = true;
      window.__smarttripGoogleMapsPromise = undefined;
      reject(new Error(msg));
    };

    const timeout = window.setTimeout(() => {
      finishErr("Timed out loading Google Maps JavaScript API.");
    }, LOAD_TIMEOUT_MS);

    const prevAuthFailure = window.gm_authFailure;
    window.gm_authFailure = () => {
      window.clearTimeout(timeout);
      prevAuthFailure?.();
      finishErr(
        "Google Maps authentication failed. Check NEXT_PUBLIC_GOOGLE_MAPS_API_KEY and HTTP referrer restrictions."
      );
    };

    const existing = document.getElementById(SCRIPT_ID) as HTMLScriptElement | null;
    if (existing) {
      const checkReady = () => {
        if (window.google?.maps?.Map) {
          window.clearTimeout(timeout);
          if (!settled) {
            settled = true;
            resolve(window.google.maps);
          }
        }
      };
      existing.addEventListener("load", checkReady);
      existing.addEventListener("error", () => {
        window.clearTimeout(timeout);
        finishErr("Failed to load Google Maps script.");
      });
      checkReady();
      return;
    }

    const script = document.createElement("script");
    script.id = SCRIPT_ID;
    script.async = true;
    script.defer = true;
    script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(
      apiKey
    )}&v=weekly`;

    script.onload = () => {
      window.clearTimeout(timeout);
      if (window.google?.maps?.Map) {
        if (!settled) {
          settled = true;
          resolve(window.google.maps);
        }
      } else {
        finishErr("Google Maps script loaded but google.maps.Map is unavailable.");
      }
    };

    script.onerror = () => {
      window.clearTimeout(timeout);
      finishErr("Network error loading Google Maps JavaScript API.");
    };

    document.head.appendChild(script);
  });

  window.__smarttripGoogleMapsPromise = promise;
  return promise;
}
