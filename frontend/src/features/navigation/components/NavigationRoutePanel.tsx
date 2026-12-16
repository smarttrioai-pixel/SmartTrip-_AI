"use client";

import React, { useState } from "react";
import {
  ArrowUpDown,
  Bike,
  Bookmark,
  BookmarkCheck,
  Car,
  ChevronDown,
  ChevronUp,
  Clock,
  Compass,
  Footprints,
  Fuel,
  Hospital,
  Hotel,
  Loader2,
  MapPin,
  ParkingSquare,
  Plus,
  Route,
  SlidersHorizontal,
  Star,
  Trash2,
  TrainFront,
  Trees,
  Utensils,
  X,
} from "lucide-react";
import { cn } from "@/shared/lib/utils";
import type {
  NearbyPoiCategory,
  PoiItem,
  RouteResult,
  RouteStopInput,
  RoutingPreference,
  SavedRouteItem,
  TravelMode,
} from "@/features/navigation/data/navigationApi";
import { LocationAutocompleteInput } from "./LocationAutocompleteInput";

interface StopDraft {
  id: string;
  text: string;
  point: RouteStopInput | null;
}

interface NavigationRoutePanelProps {
  originText: string;
  originPoint: RouteStopInput | null;
  onOriginTextChange: (t: string) => void;
  onOriginSelect: (p: RouteStopInput) => void;
  onUseCurrentLocation: () => void;
  isLocating: boolean;

  destinationText: string;
  destinationPoint: RouteStopInput | null;
  onDestinationTextChange: (t: string) => void;
  onDestinationSelect: (p: RouteStopInput) => void;

  stops: StopDraft[];
  onAddEmptyStop: () => void;
  onStopTextChange: (id: string, t: string) => void;
  onStopSelect: (id: string, p: RouteStopInput) => void;
  onRemoveStop: (id: string) => void;
  onMoveStop: (id: string, direction: "up" | "down") => void;
  onSwapOriginDest: () => void;

  travelMode: TravelMode;
  onTravelModeChange: (m: TravelMode) => void;
  avoidTolls: boolean;
  onAvoidTollsChange: (v: boolean) => void;
  avoidHighways: boolean;
  onAvoidHighwaysChange: (v: boolean) => void;
  routingPreference: RoutingPreference;
  onRoutingPreferenceChange: (p: RoutingPreference) => void;

  onCalculateRoute: () => void;
  isCalculating: boolean;
  routeError: string | null;

  route: RouteResult | null;
  selectedAlternativeIndex: number;
  onSelectAlternative: (idx: number) => void;

  activeStepIndex: number | null;
  onSelectStep: (idx: number) => void;

  poiCategory: NearbyPoiCategory;
  onPoiCategoryChange: (cat: NearbyPoiCategory) => void;
  nearbyPois: PoiItem[];
  isLoadingPois: boolean;
  onFocusPoi: (poi: PoiItem) => void;
  onAddPoiAsStop: (poi: PoiItem) => void;

  savedRoutes: SavedRouteItem[];
  onSaveCurrentRoute: (name: string) => Promise<void>;
  isSavingRoute: boolean;
  onLoadSavedRoute: (item: SavedRouteItem) => void;
  onDeleteSavedRoute: (id: string) => void;
}

const TRAVEL_MODES: Array<{ id: TravelMode; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: "driving", label: "Driving", icon: Car },
  { id: "two_wheeler", label: "2-Wheeler", icon: Compass },
  { id: "transit", label: "Transit", icon: TrainFront },
  { id: "walking", label: "Walking", icon: Footprints },
  { id: "cycling", label: "Cycling", icon: Bike },
];

const POI_CATEGORIES: Array<{
  id: NearbyPoiCategory;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  { id: "restaurants", label: "Restaurants", icon: Utensils },
  { id: "fuel_stations", label: "Fuel", icon: Fuel },
  { id: "hotels", label: "Hotels", icon: Hotel },
  { id: "tourist_attractions", label: "Attractions", icon: MapPin },
  { id: "hospitals", label: "Hospitals", icon: Hospital },
  { id: "parking", label: "Parking", icon: ParkingSquare },
  { id: "rest_areas", label: "Rest areas", icon: Trees },
];

export function NavigationRoutePanel({
  originText,
  originPoint,
  onOriginTextChange,
  onOriginSelect,
  onUseCurrentLocation,
  isLocating,
  destinationText,
  destinationPoint,
  onDestinationTextChange,
  onDestinationSelect,
  stops,
  onAddEmptyStop,
  onStopTextChange,
  onStopSelect,
  onRemoveStop,
  onMoveStop,
  onSwapOriginDest,
  travelMode,
  onTravelModeChange,
  avoidTolls,
  onAvoidTollsChange,
  avoidHighways,
  onAvoidHighwaysChange,
  routingPreference,
  onRoutingPreferenceChange,
  onCalculateRoute,
  isCalculating,
  routeError,
  route,
  selectedAlternativeIndex,
  onSelectAlternative,
  activeStepIndex,
  onSelectStep,
  poiCategory,
  onPoiCategoryChange,
  nearbyPois,
  isLoadingPois,
  onFocusPoi,
  onAddPoiAsStop,
  savedRoutes,
  onSaveCurrentRoute,
  isSavingRoute,
  onLoadSavedRoute,
  onDeleteSavedRoute,
}: NavigationRoutePanelProps) {
  const [savedDrawerOpen, setSavedDrawerOpen] = useState(false);
  const [showSavePrompt, setShowSavePrompt] = useState(false);
  const [routeNameInput, setRouteNameInput] = useState("");
  const [guidanceOpen, setGuidanceOpen] = useState(true);
  const [poisOpen, setPoisOpen] = useState(true);
  const [prefsOpen, setPrefsOpen] = useState(false);

  const activeAlt =
    selectedAlternativeIndex > 0 && route?.alternatives?.[selectedAlternativeIndex - 1]
      ? route.alternatives[selectedAlternativeIndex - 1]
      : null;

  const displayDistance = activeAlt ? activeAlt.distance_km : route?.distance_km;
  const displayEta = activeAlt ? activeAlt.eta_formatted : route?.eta_formatted;
  const displaySummary = activeAlt ? activeAlt.road_summary : route?.road_summary;
  const displaySteps = activeAlt ? activeAlt.steps : route?.steps || [];
  const displayToll = activeAlt ? activeAlt.toll_info : route?.toll_info;
  const displayTraffic = activeAlt ? activeAlt.traffic_status : route?.traffic_status;

  const handleConfirmSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!routeNameInput.trim()) return;
    await onSaveCurrentRoute(routeNameInput.trim());
    setRouteNameInput("");
    setShowSavePrompt(false);
    setSavedDrawerOpen(true);
  };

  return (
    <div className="flex h-full flex-col bg-white">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3.5">
        <div>
          <h1 className="text-base font-bold tracking-tight text-slate-900">Smart Navigation</h1>
          <p className="text-xs text-slate-500">Multi-stop route planning &amp; nearby discovery</p>
        </div>
        <button
          type="button"
          onClick={() => setSavedDrawerOpen((prev) => !prev)}
          className={cn(
            "flex items-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-semibold transition",
            savedDrawerOpen
              ? "border-emerald-500 bg-emerald-50 text-emerald-700"
              : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
          )}
        >
          <Bookmark className="h-3.5 w-3.5" />
          <span>Saved ({savedRoutes.length})</span>
        </button>
      </div>

      {/* Scrollable Body */}
      <div className="flex-1 space-y-4 overflow-y-auto p-4">
        {/* Saved Routes Drawer */}
        {savedDrawerOpen && (
          <div className="rounded-2xl border border-emerald-200 bg-emerald-50/40 p-3">
            <div className="flex items-center justify-between">
              <h2 className="text-xs font-bold uppercase tracking-wide text-emerald-800">Saved Routes</h2>
              {route && originPoint && destinationPoint && (
                <button
                  type="button"
                  onClick={() => {
                    setRouteNameInput(`${originPoint.label} → ${destinationPoint.label}`);
                    setShowSavePrompt((prev) => !prev);
                  }}
                  className="text-xs font-semibold text-emerald-700 hover:underline"
                >
                  + Save current
                </button>
              )}
            </div>

            {showSavePrompt && (
              <form onSubmit={handleConfirmSave} className="mt-2 flex gap-1.5">
                <input
                  type="text"
                  value={routeNameInput}
                  onChange={(e) => setRouteNameInput(e.target.value)}
                  placeholder="Name this route..."
                  className="min-w-0 flex-1 rounded-lg border border-emerald-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-emerald-500 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={isSavingRoute}
                  className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                >
                  {isSavingRoute ? "Saving..." : "Save"}
                </button>
              </form>
            )}

            {savedRoutes.length === 0 ? (
              <p className="mt-2 text-xs text-slate-500">
                No saved routes yet. Calculate a route and save it for one-click reuse.
              </p>
            ) : (
              <div className="mt-2 max-h-44 space-y-1.5 overflow-y-auto">
                {savedRoutes.map((sr) => (
                  <div
                    key={sr.id}
                    className="flex items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-2.5 py-2"
                  >
                    <button
                      type="button"
                      onClick={() => {
                        onLoadSavedRoute(sr);
                        setSavedDrawerOpen(false);
                      }}
                      className="min-w-0 flex-1 text-left"
                    >
                      <p className="truncate text-xs font-semibold text-slate-900 hover:text-emerald-700">
                        {sr.name}
                      </p>
                      <p className="truncate text-[11px] text-slate-500">
                        {sr.stops.length > 0 ? `${sr.stops.length} stops • ` : ""}
                        {sr.eta_formatted || sr.mode}
                        {sr.distance_km ? ` • ${sr.distance_km} km` : ""}
                      </p>
                    </button>
                    <button
                      type="button"
                      onClick={() => onDeleteSavedRoute(sr.id)}
                      title="Delete saved route"
                      className="rounded-md p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Route Input Panel */}
        <div className="space-y-2.5 rounded-2xl border border-slate-200 bg-white p-3 shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold uppercase tracking-wide text-slate-500">Route Planner</span>
            <button
              type="button"
              onClick={onSwapOriginDest}
              title="Swap origin and destination"
              className="flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium text-slate-600 transition hover:bg-slate-100 hover:text-emerald-700"
            >
              <ArrowUpDown className="h-3.5 w-3.5" />
              <span>Swap</span>
            </button>
          </div>

          <LocationAutocompleteInput
            badgeText="A"
            badgeVariant="origin"
            placeholder="From: starting point"
            value={originText}
            selectedPoint={originPoint}
            onChangeText={onOriginTextChange}
            onSelectPoint={onOriginSelect}
            showCurrentLocation
            onUseCurrentLocation={onUseCurrentLocation}
            isLocating={isLocating}
            biasLat={destinationPoint?.lat}
            biasLon={destinationPoint?.lon}
          />

          {/* Intermediate Stops */}
          {stops.map((stop, idx) => (
            <div key={stop.id} className="flex items-center gap-1.5">
              <div className="min-w-0 flex-1">
                <LocationAutocompleteInput
                  badgeText={String(idx + 1)}
                  badgeVariant="stop"
                  placeholder={`Stop ${idx + 1}: add waypoint`}
                  value={stop.text}
                  selectedPoint={stop.point}
                  onChangeText={(t) => onStopTextChange(stop.id, t)}
                  onSelectPoint={(p) => onStopSelect(stop.id, p)}
                  biasLat={originPoint?.lat ?? destinationPoint?.lat}
                  biasLon={originPoint?.lon ?? destinationPoint?.lon}
                />
              </div>
              <div className="flex flex-col gap-0.5">
                <button
                  type="button"
                  disabled={idx === 0}
                  onClick={() => onMoveStop(stop.id, "up")}
                  title="Move stop up"
                  className="rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30"
                >
                  <ChevronUp className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  disabled={idx === stops.length - 1}
                  onClick={() => onMoveStop(stop.id, "down")}
                  title="Move stop down"
                  className="rounded p-0.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30"
                >
                  <ChevronDown className="h-3.5 w-3.5" />
                </button>
              </div>
              <button
                type="button"
                onClick={() => onRemoveStop(stop.id)}
                title="Remove stop"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}

          <LocationAutocompleteInput
            badgeText="B"
            badgeVariant="destination"
            placeholder="To: destination"
            value={destinationText}
            selectedPoint={destinationPoint}
            onChangeText={onDestinationTextChange}
            onSelectPoint={onDestinationSelect}
            biasLat={originPoint?.lat}
            biasLon={originPoint?.lon}
          />

          <div className="flex items-center justify-between pt-0.5">
            <button
              type="button"
              onClick={onAddEmptyStop}
              disabled={stops.length >= 6}
              className="flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-50 disabled:opacity-40"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Add stop</span>
            </button>
            <button
              type="button"
              onClick={() => setPrefsOpen((p) => !p)}
              className={cn(
                "flex items-center gap-1 rounded-lg px-2 py-1 text-xs font-medium transition",
                prefsOpen ? "bg-slate-100 text-slate-900" : "text-slate-600 hover:bg-slate-100"
              )}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
              <span>Route options</span>
            </button>
          </div>

          {/* Route Preferences */}
          {prefsOpen && (
            <div className="space-y-2 border-t border-slate-100 pt-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-slate-600">Optimization</span>
                <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5">
                  {(["fastest", "shortest"] as const).map((pref) => (
                    <button
                      key={pref}
                      type="button"
                      onClick={() => onRoutingPreferenceChange(pref)}
                      className={cn(
                        "rounded-md px-2.5 py-1 text-[11px] font-semibold capitalize transition",
                        routingPreference === pref
                          ? "bg-emerald-600 text-white shadow-xs"
                          : "text-slate-600 hover:text-slate-900"
                      )}
                    >
                      {pref}
                    </button>
                  ))}
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <label className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">
                  <input
                    type="checkbox"
                    checked={avoidTolls}
                    onChange={(e) => onAvoidTollsChange(e.target.checked)}
                    className="h-3.5 w-3.5 rounded accent-emerald-600"
                  />
                  Avoid tolls
                </label>
                <label className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50">
                  <input
                    type="checkbox"
                    checked={avoidHighways}
                    onChange={(e) => onAvoidHighwaysChange(e.target.checked)}
                    className="h-3.5 w-3.5 rounded accent-emerald-600"
                  />
                  Avoid highways
                </label>
              </div>
            </div>
          )}

          {/* Travel Mode Selector */}
          <div className="grid grid-cols-5 gap-1.5 pt-1">
            {TRAVEL_MODES.map((m) => {
              const Icon = m.icon;
              const selected = travelMode === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => onTravelModeChange(m.id)}
                  className={cn(
                    "flex flex-col items-center justify-center gap-1 rounded-xl border py-2 text-[11px] font-medium transition",
                    selected
                      ? "border-emerald-600 bg-emerald-50 text-emerald-800 shadow-xs"
                      : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                  )}
                >
                  <Icon className="h-4 w-4" />
                  <span className="truncate px-0.5">{m.label}</span>
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={onCalculateRoute}
            disabled={isCalculating}
            className="flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-emerald-700 disabled:opacity-60"
          >
            {isCalculating ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>Calculating route...</span>
              </>
            ) : (
              <>
                <Route className="h-4 w-4" />
                <span>{route ? "Update Route" : "Calculate Route"}</span>
              </>
            )}
          </button>

          {routeError && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
              {routeError}
            </div>
          )}
        </div>

        {/* Route Summary Card */}
        {route && (
          <div className="space-y-3 rounded-2xl border border-slate-200 bg-white p-3.5 shadow-xs">
            <div className="flex items-start justify-between gap-2">
              <div>
                <p className="text-xs font-semibold uppercase tracking-wide text-emerald-700">
                  Route Summary
                </p>
                <div className="mt-1 flex items-baseline gap-2.5">
                  <span className="text-2xl font-bold text-slate-900">{displayEta}</span>
                  <span className="text-sm font-semibold text-slate-500">({displayDistance} km)</span>
                </div>
                {displaySummary && (
                  <p className="mt-0.5 text-xs text-slate-600">Primary corridor: {displaySummary}</p>
                )}
              </div>
              <button
                type="button"
                onClick={() => {
                  setRouteNameInput(
                    `${originPoint?.label || "Origin"} → ${destinationPoint?.label || "Destination"}`
                  );
                  setSavedDrawerOpen(true);
                  setShowSavePrompt(true);
                }}
                title="Save this route"
                className="flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-700 hover:bg-emerald-100"
              >
                <BookmarkCheck className="h-3.5 w-3.5" />
                <span>Save</span>
              </button>
            </div>

            {/* Honest capability / preference notices */}
            {route.mode_note && (
              <div className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                {route.mode_note}
              </div>
            )}
            {route.preferences_applied?.note && (
              <div className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
                {route.preferences_applied.note}
              </div>
            )}

            <div className="flex flex-wrap gap-1.5">
              <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium capitalize text-slate-700">
                {route.mode.replace("_", "-")}
              </span>
              {displayTraffic && (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-medium text-emerald-700">
                  <Clock className="h-3 w-3" />
                  {displayTraffic}
                </span>
              )}
              {displayToll && (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2.5 py-0.5 text-[11px] font-medium text-amber-800">
                  Est. tolls: {displayToll.currency} {displayToll.estimated_amount} (estimate)
                </span>
              )}
            </div>

            {/* Alternative Routes */}
            {route.alternatives && route.alternatives.length > 0 && (
              <div className="space-y-1.5 border-t border-slate-100 pt-2.5">
                <p className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
                  Alternative Routes
                </p>
                <div className="grid grid-cols-1 gap-1.5">
                  {[
                    {
                      idx: 0,
                      summary: route.road_summary || "Primary route",
                      eta: route.eta_formatted,
                      dist: route.distance_km,
                    },
                    ...route.alternatives.map((a, i) => ({
                      idx: i + 1,
                      summary: a.road_summary || a.summary || `Alternative ${i + 1}`,
                      eta: a.eta_formatted,
                      dist: a.distance_km,
                    })),
                  ].map((opt) => (
                    <button
                      key={opt.idx}
                      type="button"
                      onClick={() => onSelectAlternative(opt.idx)}
                      className={cn(
                        "flex items-center justify-between rounded-xl border px-3 py-2 text-left text-xs transition",
                        selectedAlternativeIndex === opt.idx
                          ? "border-emerald-500 bg-emerald-50/70 text-emerald-950"
                          : "border-slate-200 bg-slate-50/50 text-slate-700 hover:bg-slate-100"
                      )}
                    >
                      <span className="truncate pr-2 font-medium">{opt.summary}</span>
                      <span className="shrink-0 font-semibold">
                        {opt.eta} • {opt.dist} km
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Turn-by-Turn Route Guidance */}
        {route && (
          <div className="rounded-2xl border border-slate-200 bg-white shadow-xs">
            <button
              type="button"
              onClick={() => setGuidanceOpen((prev) => !prev)}
              className="flex w-full items-center justify-between px-3.5 py-3 text-left"
            >
              <div>
                <p className="text-xs font-bold uppercase tracking-wide text-slate-800">
                  Route Guidance ({displaySteps.length} steps)
                </p>
                <p className="text-[11px] text-slate-500">
                  Turn-by-turn route overview (not live GPS progress)
                </p>
              </div>
              {guidanceOpen ? (
                <ChevronUp className="h-4 w-4 text-slate-400" />
              ) : (
                <ChevronDown className="h-4 w-4 text-slate-400" />
              )}
            </button>
            {guidanceOpen && (
              <div className="max-h-64 divide-y divide-slate-100 overflow-y-auto border-t border-slate-100 px-2 py-1">
                {displaySteps.length === 0 ? (
                  <p className="px-2 py-3 text-xs text-slate-500">
                    Detailed turn steps unavailable for this route.
                  </p>
                ) : (
                  displaySteps.map((step, idx) => (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => onSelectStep(idx)}
                      className={cn(
                        "flex w-full items-start gap-2.5 rounded-lg px-2 py-2 text-left transition",
                        activeStepIndex === idx ? "bg-emerald-50" : "hover:bg-slate-50"
                      )}
                    >
                      <span
                        className={cn(
                          "mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-bold",
                          activeStepIndex === idx
                            ? "bg-emerald-600 text-white"
                            : "bg-slate-100 text-slate-600"
                        )}
                      >
                        {idx + 1}
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className="text-xs font-medium text-slate-800">{step.instruction}</p>
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                          <span>{step.distance_km} km</span>
                          {step.road_name && (
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                              {step.road_name}
                            </span>
                          )}
                          {step.maneuver && (
                            <span className="text-[10px] lowercase text-slate-400">
                              {step.maneuver.replace(/_/g, " ")}
                            </span>
                          )}
                        </div>
                      </div>
                    </button>
                  ))
                )}
              </div>
            )}
          </div>
        )}

        {/* Expandable Nearby Points of Interest */}
        <div className="rounded-2xl border border-slate-200 bg-white shadow-xs">
          <button
            type="button"
            onClick={() => setPoisOpen((prev) => !prev)}
            className="flex w-full items-center justify-between px-3.5 py-3 text-left"
          >
            <div>
              <p className="text-xs font-bold uppercase tracking-wide text-slate-800">
                Nearby Points of Interest
              </p>
              <p className="text-[11px] text-slate-500">
                Discover stops around {destinationPoint?.label || originPoint?.label || "your route"}
              </p>
            </div>
            {poisOpen ? (
              <ChevronUp className="h-4 w-4 text-slate-400" />
            ) : (
              <ChevronDown className="h-4 w-4 text-slate-400" />
            )}
          </button>

          {poisOpen && (
            <div className="space-y-2.5 border-t border-slate-100 p-3">
              {/* Category Chips */}
              <div className="flex flex-wrap gap-1.5">
                {POI_CATEGORIES.map((cat) => {
                  const Icon = cat.icon;
                  const active = poiCategory === cat.id;
                  return (
                    <button
                      key={cat.id}
                      type="button"
                      onClick={() => onPoiCategoryChange(cat.id)}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-medium transition",
                        active
                          ? "border-emerald-600 bg-emerald-600 text-white"
                          : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                      )}
                    >
                      <Icon className="h-3 w-3" />
                      <span>{cat.label}</span>
                    </button>
                  );
                })}
              </div>

              {!originPoint && !destinationPoint ? (
                <p className="py-2 text-xs text-slate-500">
                  Select an origin or destination above to discover nearby places.
                </p>
              ) : isLoadingPois ? (
                <div className="flex items-center gap-2 py-3 text-xs text-slate-500">
                  <Loader2 className="h-4 w-4 animate-spin text-emerald-600" />
                  Searching real places nearby...
                </div>
              ) : nearbyPois.length === 0 ? (
                <p className="py-2 text-xs text-slate-500">
                  No places found for this category nearby.
                </p>
              ) : (
                <div className="max-h-72 space-y-2 overflow-y-auto pr-0.5">
                  {nearbyPois.map((poi) => {
                    const distText =
                      poi.distance_m >= 1000
                        ? `${(poi.distance_m / 1000).toFixed(1)} km`
                        : `${poi.distance_m} m`;
                    return (
                      <div
                        key={poi.place_id}
                        className="rounded-xl border border-slate-200 bg-slate-50/50 p-2.5 transition hover:border-emerald-300 hover:bg-white"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-xs font-semibold text-slate-900">{poi.name}</p>
                            {poi.address && (
                              <p className="truncate text-[11px] text-slate-500">{poi.address}</p>
                            )}
                          </div>
                          {poi.rating !== null && poi.rating !== undefined && (
                            <span className="inline-flex shrink-0 items-center gap-0.5 rounded-md bg-amber-50 px-1.5 py-0.5 text-[11px] font-semibold text-amber-800">
                              <Star className="h-3 w-3 fill-amber-400 text-amber-400" />
                              {poi.rating.toFixed(1)}
                            </span>
                          )}
                        </div>

                        <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-500">
                          <span>{distText}</span>
                          {poi.is_open === true && (
                            <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700">
                              Open now
                            </span>
                          )}
                          {poi.is_open === false && (
                            <span className="rounded bg-rose-50 px-1.5 py-0.5 text-[10px] font-semibold text-rose-700">
                              Closed
                            </span>
                          )}
                          {poi.source && (
                            <span className="ml-auto text-[10px] text-slate-400">
                              {poi.source === "google_places" ? "Google Places" : "Geoapify"}
                            </span>
                          )}
                        </div>

                        <div className="mt-2 flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => onFocusPoi(poi)}
                            className="flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:bg-slate-100"
                          >
                            View on map
                          </button>
                          <button
                            type="button"
                            onClick={() => onAddPoiAsStop(poi)}
                            className="flex-1 rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white transition hover:bg-emerald-700"
                          >
                            + Add as stop
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
