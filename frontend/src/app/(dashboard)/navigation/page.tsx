"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Map, PanelLeftClose, PanelLeftOpen, Route as RouteIcon } from "lucide-react";
import { cn } from "@/shared/lib/utils";
import {
  navigationApi,
  type NearbyPoiCategory,
  type PoiItem,
  type RouteResult,
  type RouteStopInput,
  type RoutingPreference,
  type SavedRouteItem,
  type TravelMode,
} from "@/features/navigation/data/navigationApi";
import {
  useDeleteSavedRoute,
  useNearbyPois,
  useSavedRoutes,
  useSaveRoute,
} from "@/features/navigation/hooks/useNavigation";
import { NavigationMapPanel } from "@/features/navigation/components/NavigationMapPanel";
import { NavigationRoutePanel } from "@/features/navigation/components/NavigationRoutePanel";

interface StopDraft {
  id: string;
  text: string;
  point: RouteStopInput | null;
}

export default function NavigationPage() {
  const [originText, setOriginText] = useState("");
  const [originPoint, setOriginPoint] = useState<RouteStopInput | null>(null);
  const [isLocating, setIsLocating] = useState(false);

  const [destinationText, setDestinationText] = useState("");
  const [destinationPoint, setDestinationPoint] = useState<RouteStopInput | null>(null);

  const [stops, setStops] = useState<StopDraft[]>([]);

  const [travelMode, setTravelMode] = useState<TravelMode>("driving");
  const [avoidTolls, setAvoidTolls] = useState(false);
  const [avoidHighways, setAvoidHighways] = useState(false);
  const [routingPreference, setRoutingPreference] = useState<RoutingPreference>("fastest");

  const [route, setRoute] = useState<RouteResult | null>(null);
  const [selectedAlternativeIndex, setSelectedAlternativeIndex] = useState(0);
  const [activeStepIndex, setActiveStepIndex] = useState<number | null>(null);
  const [isCalculating, setIsCalculating] = useState(false);
  const [routeError, setRouteError] = useState<string | null>(null);

  const [poiCategory, setPoiCategory] = useState<NearbyPoiCategory>("tourist_attractions");
  const [focusedPoi, setFocusedPoi] = useState<PoiItem | null>(null);

  // Responsive controls (tablet collapse & mobile tabs)
  const [panelCollapsed, setPanelCollapsed] = useState(false);
  const [mobileTab, setMobileTab] = useState<"route" | "map">("route");

  const poiAnchor = destinationPoint || originPoint;
  const { data: nearbyPois = [], isFetching: isLoadingPois } = useNearbyPois(
    poiAnchor?.lat,
    poiAnchor?.lon,
    5000,
    poiCategory
  );

  useEffect(() => {
    if (typeof window === "undefined") return;
    const destParam = new URLSearchParams(window.location.search).get("destination")?.trim();
    if (!destParam) return;
    setDestinationText(destParam);
    navigationApi
      .geocode(destParam)
      .then((geo) => {
        setDestinationPoint({
          lat: geo.lat,
          lon: geo.lon,
          label: destParam,
        });
      })
      .catch(() => undefined);
  }, []);

  const { data: savedRoutes = [] } = useSavedRoutes();
  const saveRouteMutation = useSaveRoute();
  const deleteRouteMutation = useDeleteSavedRoute();

  const resolveTextPoint = async (
    text: string,
    existing: RouteStopInput | null
  ): Promise<RouteStopInput | null> => {
    const trimmed = text.trim();
    if (!trimmed) return null;
    if (existing && existing.label.trim().toLowerCase() === trimmed.toLowerCase()) {
      return existing;
    }
    try {
      const geo = await navigationApi.geocode(trimmed);
      return {
        lat: geo.lat,
        lon: geo.lon,
        label: trimmed,
      };
    } catch {
      return null;
    }
  };

  const executeRouteCalculation = useCallback(
    async (
      orig: RouteStopInput,
      dest: RouteStopInput,
      waypoints: RouteStopInput[],
      mode: TravelMode,
      tolls: boolean,
      highways: boolean,
      pref: RoutingPreference
    ) => {
      setIsCalculating(true);
      setRouteError(null);
      try {
        const res = await navigationApi.calculateMultiStopRoute({
          origin: orig,
          destination: dest,
          stops: waypoints,
          mode,
          avoid_tolls: tolls,
          avoid_highways: highways,
          routing_preference: pref,
          include_alternatives: true,
        });
        setRoute(res);
        setSelectedAlternativeIndex(0);
        setActiveStepIndex(null);
      } catch (err) {
        // Preserve previous route on recalculation failure!
        setRouteError(
          err instanceof Error
            ? `Could not calculate route: ${err.message}`
            : "Could not calculate route. Previous route preserved."
        );
      } finally {
        setIsCalculating(false);
      }
    },
    []
  );

  const handleCalculateRoute = async () => {
    setRouteError(null);
    const resolvedOrig = await resolveTextPoint(originText, originPoint);
    if (!resolvedOrig) {
      setRouteError("Please choose or enter a valid starting location.");
      return;
    }
    setOriginPoint(resolvedOrig);

    const resolvedDest = await resolveTextPoint(destinationText, destinationPoint);
    if (!resolvedDest) {
      setRouteError("Please choose or enter a valid destination.");
      return;
    }
    setDestinationPoint(resolvedDest);

    const resolvedStops: RouteStopInput[] = [];
    for (const s of stops) {
      if (!s.text.trim()) continue;
      const sp = await resolveTextPoint(s.text, s.point);
      if (!sp) {
        setRouteError(`Could not find location for stop "${s.text}".`);
        return;
      }
      resolvedStops.push(sp);
    }

    await executeRouteCalculation(
      resolvedOrig,
      resolvedDest,
      resolvedStops,
      travelMode,
      avoidTolls,
      avoidHighways,
      routingPreference
    );
  };

  // Auto-recalculate when mode or preferences change if both endpoints already exist
  useEffect(() => {
    if (!route || !originPoint || !destinationPoint) return;
    const validStops = stops.map((s) => s.point).filter((p): p is RouteStopInput => p !== null);
    executeRouteCalculation(
      originPoint,
      destinationPoint,
      validStops,
      travelMode,
      avoidTolls,
      avoidHighways,
      routingPreference
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [travelMode, avoidTolls, avoidHighways, routingPreference]);

  const handleUseCurrentLocation = () => {
    if (!navigator.geolocation) {
      setRouteError("Geolocation is not supported by your browser.");
      return;
    }
    setIsLocating(true);
    setRouteError(null);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const pt: RouteStopInput = {
          lat: Number(pos.coords.latitude.toFixed(6)),
          lon: Number(pos.coords.longitude.toFixed(6)),
          label: "Current Location",
        };
        setOriginPoint(pt);
        setOriginText("Current Location");
        setIsLocating(false);
      },
      () => {
        setRouteError("Unable to access current GPS location. Enter starting address manually.");
        setIsLocating(false);
      },
      { timeout: 8000 }
    );
  };

  const handleSwapOriginDest = () => {
    const prevOrigText = originText;
    const prevOrigPt = originPoint;
    setOriginText(destinationText);
    setOriginPoint(destinationPoint);
    setDestinationText(prevOrigText);
    setDestinationPoint(prevOrigPt);
    setStops((prev) => [...prev].reverse());
  };

  const handleAddEmptyStop = () => {
    if (stops.length >= 6) return;
    setStops((prev) => [
      ...prev,
      { id: `stop-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, text: "", point: null },
    ]);
  };

  const handleMoveStop = (id: string, direction: "up" | "down") => {
    setStops((prev) => {
      const idx = prev.findIndex((s) => s.id === id);
      if (idx === -1) return prev;
      const target = direction === "up" ? idx - 1 : idx + 1;
      if (target < 0 || target >= prev.length) return prev;
      const copy = [...prev];
      const [item] = copy.splice(idx, 1);
      if (item) copy.splice(target, 0, item);
      return copy;
    });
  };

  const handleAddPoiAsStop = async (poi: PoiItem) => {
    const newPoint: RouteStopInput = { lat: poi.lat, lon: poi.lon, label: poi.name };
    const newStop: StopDraft = {
      id: `stop-${Date.now()}`,
      text: poi.name,
      point: newPoint,
    };
    const nextStops = [...stops, newStop];
    setStops(nextStops);
    setFocusedPoi(poi);

    if (originPoint && destinationPoint) {
      const validPoints = nextStops.map((s) => s.point).filter((p): p is RouteStopInput => p !== null);
      await executeRouteCalculation(
        originPoint,
        destinationPoint,
        validPoints,
        travelMode,
        avoidTolls,
        avoidHighways,
        routingPreference
      );
    }
  };

  const handleSaveCurrentRoute = async (name: string) => {
    if (!originPoint || !destinationPoint) return;
    const validStops = stops.map((s) => s.point).filter((p): p is RouteStopInput => p !== null);
    await saveRouteMutation.mutateAsync({
      name,
      origin: originPoint,
      destination: destinationPoint,
      stops: validStops,
      mode: travelMode,
      avoid_tolls: avoidTolls,
      avoid_highways: avoidHighways,
      routing_preference: routingPreference,
      distance_km: route?.distance_km ?? null,
      duration_minutes: route?.duration_minutes ?? null,
      eta_formatted: route?.eta_formatted ?? null,
    });
  };

  const handleLoadSavedRoute = async (sr: SavedRouteItem) => {
    setOriginPoint(sr.origin);
    setOriginText(sr.origin.label);
    setDestinationPoint(sr.destination);
    setDestinationText(sr.destination.label);
    setStops(
      sr.stops.map((s, idx) => ({
        id: `saved-stop-${idx}-${Date.now()}`,
        text: s.label,
        point: s,
      }))
    );
    setTravelMode(sr.mode || "driving");
    setAvoidTolls(Boolean(sr.avoid_tolls));
    setAvoidHighways(Boolean(sr.avoid_highways));
    setRoutingPreference(sr.routing_preference || "fastest");
    await executeRouteCalculation(
      sr.origin,
      sr.destination,
      sr.stops,
      sr.mode || "driving",
      Boolean(sr.avoid_tolls),
      Boolean(sr.avoid_highways),
      sr.routing_preference || "fastest"
    );
  };

  const resolvedStopsList = stops.map((s) => s.point).filter((p): p is RouteStopInput => p !== null);

  return (
    <div className="flex h-full w-full flex-col overflow-hidden bg-slate-50">
      {/* Mobile Tab Switcher */}
      <div className="flex items-center gap-2 border-b border-slate-200 bg-white px-3 py-2 md:hidden">
        <button
          type="button"
          onClick={() => setMobileTab("route")}
          className={cn(
            "flex flex-1 items-center justify-center gap-1.5 rounded-xl py-2 text-xs font-semibold transition",
            mobileTab === "route" ? "bg-emerald-600 text-white" : "bg-slate-100 text-slate-700"
          )}
        >
          <RouteIcon className="h-3.5 w-3.5" />
          <span>Route Plan</span>
        </button>
        <button
          type="button"
          onClick={() => setMobileTab("map")}
          className={cn(
            "flex flex-1 items-center justify-center gap-1.5 rounded-xl py-2 text-xs font-semibold transition",
            mobileTab === "map" ? "bg-emerald-600 text-white" : "bg-slate-100 text-slate-700"
          )}
        >
          <Map className="h-3.5 w-3.5" />
          <span>Interactive Map</span>
        </button>
      </div>

      {/* Main Split Workspace */}
      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {/* Center-Left Route Planning & Summary Panel */}
        <aside
          className={cn(
            "h-full shrink-0 border-r border-slate-200 bg-white transition-all duration-200",
            mobileTab === "route" ? "w-full md:block" : "hidden md:block",
            panelCollapsed ? "md:w-0 md:overflow-hidden md:border-r-0" : "md:w-[390px] xl:w-[430px]"
          )}
        >
          <NavigationRoutePanel
            originText={originText}
            originPoint={originPoint}
            onOriginTextChange={(t) => {
              setOriginText(t);
              if (!t.trim()) setOriginPoint(null);
            }}
            onOriginSelect={(pt) => {
              setOriginPoint(pt);
              setOriginText(pt.label);
            }}
            onUseCurrentLocation={handleUseCurrentLocation}
            isLocating={isLocating}
            destinationText={destinationText}
            destinationPoint={destinationPoint}
            onDestinationTextChange={(t) => {
              setDestinationText(t);
              if (!t.trim()) setDestinationPoint(null);
            }}
            onDestinationSelect={(pt) => {
              setDestinationPoint(pt);
              setDestinationText(pt.label);
            }}
            stops={stops}
            onAddEmptyStop={handleAddEmptyStop}
            onStopTextChange={(id, t) =>
              setStops((prev) =>
                prev.map((s) => (s.id === id ? { ...s, text: t, point: t.trim() ? s.point : null } : s))
              )
            }
            onStopSelect={(id, p) =>
              setStops((prev) => prev.map((s) => (s.id === id ? { ...s, text: p.label, point: p } : s)))
            }
            onRemoveStop={(id) => setStops((prev) => prev.filter((s) => s.id !== id))}
            onMoveStop={handleMoveStop}
            onSwapOriginDest={handleSwapOriginDest}
            travelMode={travelMode}
            onTravelModeChange={setTravelMode}
            avoidTolls={avoidTolls}
            onAvoidTollsChange={setAvoidTolls}
            avoidHighways={avoidHighways}
            onAvoidHighwaysChange={setAvoidHighways}
            routingPreference={routingPreference}
            onRoutingPreferenceChange={setRoutingPreference}
            onCalculateRoute={handleCalculateRoute}
            isCalculating={isCalculating}
            routeError={routeError}
            route={route}
            selectedAlternativeIndex={selectedAlternativeIndex}
            onSelectAlternative={setSelectedAlternativeIndex}
            activeStepIndex={activeStepIndex}
            onSelectStep={setActiveStepIndex}
            poiCategory={poiCategory}
            onPoiCategoryChange={setPoiCategory}
            nearbyPois={nearbyPois}
            isLoadingPois={isLoadingPois}
            onFocusPoi={(poi) => {
              setFocusedPoi(poi);
              setMobileTab("map");
            }}
            onAddPoiAsStop={handleAddPoiAsStop}
            savedRoutes={savedRoutes}
            onSaveCurrentRoute={handleSaveCurrentRoute}
            isSavingRoute={saveRouteMutation.isPending}
            onLoadSavedRoute={handleLoadSavedRoute}
            onDeleteSavedRoute={(id) => deleteRouteMutation.mutate(id)}
          />
        </aside>

        {/* Right Interactive Google Maps Panel */}
        <section
          className={cn(
            "relative min-w-0 flex-1 h-full",
            mobileTab === "map" ? "block" : "hidden md:block"
          )}
        >
          {/* Tablet / Desktop collapse toggle */}
          <button
            type="button"
            onClick={() => setPanelCollapsed((prev) => !prev)}
            title={panelCollapsed ? "Show route panel" : "Hide route panel"}
            className="hidden md:flex absolute right-4 top-4 z-20 items-center gap-1.5 rounded-xl border border-slate-200 bg-white/95 px-3 py-1.5 text-xs font-semibold text-slate-700 shadow-md backdrop-blur-sm transition hover:bg-emerald-50 hover:text-emerald-700"
          >
            {panelCollapsed ? (
              <>
                <PanelLeftOpen className="h-4 w-4" />
                <span>Show Panel</span>
              </>
            ) : (
              <>
                <PanelLeftClose className="h-4 w-4" />
                <span>Expand Map</span>
              </>
            )}
          </button>

          <NavigationMapPanel
            originPoint={originPoint}
            destinationPoint={destinationPoint}
            stops={resolvedStopsList}
            route={route}
            selectedAlternativeIndex={selectedAlternativeIndex}
            onSelectAlternative={setSelectedAlternativeIndex}
            focusedPoi={focusedPoi}
            nearbyPois={nearbyPois}
          />
        </section>
      </div>
    </div>
  );
}
