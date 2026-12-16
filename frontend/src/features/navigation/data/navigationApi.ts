import { apiClient } from "@/core/api/apiClient";

export type TravelMode = "driving" | "two_wheeler" | "transit" | "walking" | "cycling";
export type RoutingPreference = "fastest" | "shortest";

export type NearbyPoiCategory =
  | "restaurants"
  | "fuel_stations"
  | "hotels"
  | "tourist_attractions"
  | "hospitals"
  | "parking"
  | "rest_areas";

export interface GeocodeResult {
  lat: number;
  lon: number;
  display_name: string;
}

export interface AutocompleteSuggestion {
  place_id: string;
  label: string;
  secondary_text: string;
  display_name: string;
  lat: number;
  lon: number;
  source: "google_places" | "nominatim";
}

export interface RouteStopInput {
  lat: number;
  lon: number;
  label: string;
}

export interface RouteStep {
  instruction: string;
  distance_km: number;
  road_name?: string | null;
  maneuver?: string | null;
}

export interface TollInfo {
  currency: string;
  estimated_amount: number;
  is_estimate: boolean;
}

export interface AlternativeRoute {
  id: string;
  summary: string;
  road_summary: string;
  distance_km: number;
  duration_minutes: number;
  eta_formatted: string;
  coordinates: [number, number][];
  steps: RouteStep[];
  traffic_status?: string | null;
  toll_info?: TollInfo | null;
  warnings?: string[];
}

export interface RouteResult {
  origin: { lat: number; lon: number };
  destination: { lat: number; lon: number };
  stops?: RouteStopInput[];
  mode: string;
  mode_supported?: boolean;
  mode_note?: string | null;
  routing_preference?: RoutingPreference;
  preferences_applied?: {
    avoid_tolls: boolean;
    avoid_highways: boolean;
    note?: string | null;
  };
  distance_km: number;
  duration_minutes: number;
  eta_formatted: string;
  coordinates: [number, number][];
  steps: RouteStep[];
  road_summary?: string | null;
  traffic_status?: string | null;
  toll_info?: TollInfo | null;
  warnings?: string[];
  alternatives?: AlternativeRoute[];
  route_provider?: "google_routes" | "osrm";
}

export interface PoiItem {
  place_id: string;
  name: string;
  lat: number;
  lon: number;
  distance_m: number;
  category: string;
  address: string;
  rating?: number | null;
  user_ratings_total?: number | null;
  is_open?: boolean | null;
  opening_hours?: string | null;
  business_status?: string | null;
  source?: "google_places" | "geoapify";
}

export interface SavedRouteItem {
  id: string;
  name: string;
  origin: RouteStopInput;
  destination: RouteStopInput;
  stops: RouteStopInput[];
  mode: TravelMode;
  avoid_tolls: boolean;
  avoid_highways: boolean;
  routing_preference: RoutingPreference;
  distance_km?: number | null;
  duration_minutes?: number | null;
  eta_formatted?: string | null;
  created_at?: string | null;
}

export interface MultiStopRouteRequest {
  origin: RouteStopInput;
  destination: RouteStopInput;
  stops: RouteStopInput[];
  mode: TravelMode;
  avoid_tolls: boolean;
  avoid_highways: boolean;
  routing_preference: RoutingPreference;
  include_alternatives?: boolean;
}

export interface SaveRoutePayload {
  name: string;
  origin: RouteStopInput;
  destination: RouteStopInput;
  stops: RouteStopInput[];
  mode: TravelMode;
  avoid_tolls: boolean;
  avoid_highways: boolean;
  routing_preference: RoutingPreference;
  distance_km?: number | null;
  duration_minutes?: number | null;
  eta_formatted?: string | null;
}

export const navigationApi = {
  async geocode(query: string): Promise<GeocodeResult> {
    const { data } = await apiClient.get<GeocodeResult>("/navigation/geocode", {
      params: { q: query },
    });
    return data;
  },

  async autocomplete(
    query: string,
    lat?: number,
    lon?: number,
    limit: number = 5
  ): Promise<AutocompleteSuggestion[]> {
    const { data } = await apiClient.get<AutocompleteSuggestion[]>("/navigation/autocomplete", {
      params: { q: query, ...(lat !== undefined && lon !== undefined ? { lat, lon } : {}), limit },
    });
    return data;
  },

  async calculateRoute(
    originLat: number,
    originLon: number,
    destLat: number,
    destLon: number,
    mode: string = "driving"
  ): Promise<RouteResult> {
    const { data } = await apiClient.get<RouteResult>("/navigation/route", {
      params: {
        origin_lat: originLat,
        origin_lon: originLon,
        dest_lat: destLat,
        dest_lon: destLon,
        mode,
      },
    });
    return data;
  },

  async calculateMultiStopRoute(payload: MultiStopRouteRequest): Promise<RouteResult> {
    const { data } = await apiClient.post<RouteResult>("/navigation/route", payload);
    return data;
  },

  async getNearbyPois(
    lat: number,
    lon: number,
    radiusM: number = 5000,
    category: NearbyPoiCategory = "tourist_attractions"
  ): Promise<PoiItem[]> {
    const { data } = await apiClient.get<PoiItem[]>("/navigation/nearby", {
      params: { lat, lon, radius_m: radiusM, category },
    });
    return data;
  },

  async listSavedRoutes(): Promise<SavedRouteItem[]> {
    const { data } = await apiClient.get<SavedRouteItem[]>("/navigation/saved-routes");
    return data;
  },

  async saveRoute(payload: SaveRoutePayload): Promise<SavedRouteItem> {
    const { data } = await apiClient.post<SavedRouteItem>("/navigation/saved-routes", payload);
    return data;
  },

  async deleteSavedRoute(routeId: string): Promise<void> {
    await apiClient.delete(`/navigation/saved-routes/${routeId}`);
  },
};
