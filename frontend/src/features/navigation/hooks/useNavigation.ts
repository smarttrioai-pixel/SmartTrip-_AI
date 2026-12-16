import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  navigationApi,
  type NearbyPoiCategory,
  type SaveRoutePayload,
} from "@/features/navigation/data/navigationApi";

export function useGeocode(query: string) {
  return useQuery({
    queryKey: ["navigation", "geocode", query],
    queryFn: () => navigationApi.geocode(query),
    enabled: Boolean(query && query.trim().length > 2),
    staleTime: 1000 * 60 * 30,
  });
}

export function useLocationAutocomplete(query: string, lat?: number, lon?: number) {
  return useQuery({
    queryKey: ["navigation", "autocomplete", query, lat, lon],
    queryFn: () => navigationApi.autocomplete(query, lat, lon, 5),
    enabled: Boolean(query && query.trim().length >= 2),
    staleTime: 1000 * 60 * 10,
  });
}

export function useRoute(
  originLat: number,
  originLon: number,
  destLat: number,
  destLon: number,
  mode: string = "driving"
) {
  return useQuery({
    queryKey: ["navigation", "route", originLat, originLon, destLat, destLon, mode],
    queryFn: () => navigationApi.calculateRoute(originLat, originLon, destLat, destLon, mode),
    enabled: Boolean(originLat && destLat),
    staleTime: 1000 * 60 * 5,
  });
}

export function useNearbyPois(
  lat: number | null | undefined,
  lon: number | null | undefined,
  radiusM: number = 5000,
  category: NearbyPoiCategory = "tourist_attractions"
) {
  return useQuery({
    queryKey: ["navigation", "nearby", lat, lon, radiusM, category],
    queryFn: () => navigationApi.getNearbyPois(lat as number, lon as number, radiusM, category),
    enabled: Boolean(lat !== null && lat !== undefined && lon !== null && lon !== undefined),
    staleTime: 1000 * 60 * 15,
  });
}

export function useSavedRoutes() {
  return useQuery({
    queryKey: ["navigation", "saved-routes"],
    queryFn: () => navigationApi.listSavedRoutes(),
    staleTime: 1000 * 60 * 5,
  });
}

export function useSaveRoute() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (payload: SaveRoutePayload) => navigationApi.saveRoute(payload),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["navigation", "saved-routes"] });
    },
  });
}

export function useDeleteSavedRoute() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (routeId: string) => navigationApi.deleteSavedRoute(routeId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["navigation", "saved-routes"] });
    },
  });
}
