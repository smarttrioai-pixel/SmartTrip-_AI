"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import {
  Map as MapIcon,
  Maximize2,
  Minimize2,
  MessageSquare,
  ListTodo,
  PanelLeftClose,
  PanelLeftOpen,
} from "lucide-react";

import { chatApi } from "@/features/chat/data/chatApi";
import {
  PlannerChatPanel,
  type PlannerConversationItem,
} from "@/features/itinerary/components/PlannerChatPanel";
import { PlannerItineraryPanel } from "@/features/itinerary/components/PlannerItineraryPanel";
import { PlannerMapPanel } from "@/features/itinerary/components/PlannerMapPanel";
import { toTrip, tripApi, type TripDto } from "@/features/itinerary/data/tripApi";
import type { GenerateItineraryPayload, Trip } from "@/features/itinerary/domain/types";
import { useGenerateItinerary } from "@/features/itinerary/hooks/useTrips";
import {
  buildDefaultDates,
  isItineraryModificationRequest,
  parseTripPrompt,
} from "@/features/itinerary/lib/parseTripPrompt";
import { useEnrichedPlaces } from "@/features/places/hooks/usePlaceEnrichment";

type MobileTab = "chat" | "itinerary" | "map";

export default function TripPlannerPage() {
  const defaultDates = useMemo(() => buildDefaultDates(3), []);
  const [draftConfig, setDraftConfig] = useState<
    GenerateItineraryPayload & { numTravelers: number; accommodationPreference: string }
  >({
    destination: "",
    startDate: defaultDates.startDate,
    endDate: defaultDates.endDate,
    budget: 10000,
    currency: "INR",
    travelStyle: "balanced",
    interests: [],
    transport: "any",
    numTravelers: 1,
    accommodationPreference: "hotel",
  });

  const [generatedTrip, setGeneratedTrip] = useState<Trip | null>(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [generationComplete, setGenerationComplete] = useState(false);
  const [generationError, setGenerationError] = useState<string | null>(null);

  const [chatId, setChatId] = useState<string | undefined>(undefined);
  const [messages, setMessages] = useState<PlannerConversationItem[]>([]);
  const [isChatBusy, setIsChatBusy] = useState(false);

  const [activeDayIndex, setActiveDayIndex] = useState(0);
  const [selectedActivityKey, setSelectedActivityKey] = useState<string | null>(null);
  const [mobileTab, setMobileTab] = useState<MobileTab>("chat");
  const [tabletChatCollapsed, setTabletChatCollapsed] = useState(false);
  const [mapExpanded, setMapExpanded] = useState(false);

  const generateMutation = useGenerateItinerary();
  const isGeneratingRef = useRef(false);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const dest = new URLSearchParams(window.location.search).get("destination")?.trim();
    if (dest) {
      setDraftConfig((prev) => (prev.destination ? prev : { ...prev, destination: dest }));
    }
  }, []);

  // Lift enrichment query to workspace level so Itinerary & Map share exact coordinates
  const allActivities = useMemo(
    () => (generatedTrip?.days ?? []).flatMap((d) => d.activities),
    [generatedTrip]
  );
  const { data: enrichedPlaces, isLoading: isEnriching } = useEnrichedPlaces(
    generatedTrip?.destination ?? "",
    allActivities.map((a) => ({
      title: a.title,
      locationHint: a.location,
      category: a.category ?? undefined,
      mealType: a.mealType ?? undefined,
      foodQuery: a.foodQuery ?? undefined,
    }))
  );

  const dayOffsets = useMemo(() => {
    let cursor = 0;
    return (generatedTrip?.days ?? []).map((d) => {
      const start = cursor;
      cursor += d.activities.length;
      return start;
    });
  }, [generatedTrip]);

  const appendMessage = (msg: Omit<PlannerConversationItem, "id">) => {
    setMessages((prev) => [
      ...prev,
      { ...msg, id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}` },
    ]);
  };

  const runTripGeneration = (payload: GenerateItineraryPayload, introReply?: string) => {
    if (isGeneratingRef.current || generateMutation.isPending) return;
    isGeneratingRef.current = true;
    setGenerationComplete(false);
    setGenerationError(null);
    setIsGenerating(true);

    if (introReply) {
      appendMessage({ role: "assistant", content: introReply });
    }

    generateMutation.mutate(payload, {
      onSuccess: (trip) => {
        isGeneratingRef.current = false;
        setGenerationComplete(true);
        setTimeout(() => {
          setIsGenerating(false);
          setGeneratedTrip(trip);
          setActiveDayIndex(0);
          setSelectedActivityKey(null);
          setMobileTab("itinerary");

          const dayCount = trip.days?.length ?? 0;
          const totalStops = (trip.days ?? []).reduce(
            (acc, d) => acc + (d.activities?.length ?? 0),
            0
          );
          appendMessage({
            role: "assistant",
            content: `Your ${dayCount}-day ${trip.destination} itinerary (${totalStops} stops) is ready with verified attractions, dining options, and map pins. Ask me to tweak any day or activity!`,
            followUpSuggestions: [
              "Make Day 2 more relaxed",
              "Include more historical places",
              "Reduce the budget",
            ],
          });
        }, 700);
      },
      onError: (err) => {
        isGeneratingRef.current = false;
        const errMsg = err?.message || "Could not generate itinerary. Please try again.";
        setGenerationError(errMsg);
        setGenerationComplete(true);
        setIsGenerating(false);
        appendMessage({
          role: "assistant",
          content: `I hit a snag generating that trip: ${errMsg}. You can adjust Trip setup or ask me to retry.`,
        });
      },
    });
  };

  const handleSendMessage = async (rawText: string) => {
    const text = rawText.trim();
    if (!text || isGenerating || isChatBusy) return;

    appendMessage({ role: "user", content: text });

    // Case 1: Active trip exists — handle conversational itinerary modification OR Q&A
    if (generatedTrip) {
      if (isItineraryModificationRequest(text)) {
        setIsChatBusy(true);
        try {
          const modRes = await tripApi.modifyItinerary(generatedTrip.id, {
            user_message: text,
          });
          if (modRes.updated_trip) {
            setGeneratedTrip(toTrip(modRes.updated_trip as unknown as TripDto));
          }
          appendMessage({
            role: "assistant",
            content: modRes.conflict
              ? `Heads up: ${modRes.conflict}`
              : modRes.message || `Updated your ${generatedTrip.destination} itinerary.`,
          });
        } catch (err: unknown) {
          const msg = err instanceof Error ? err.message : "Could not modify itinerary.";
          appendMessage({ role: "assistant", content: `Modification failed: ${msg}` });
        } finally {
          setIsChatBusy(false);
        }
        return;
      }

      // If user explicitly asks to plan a brand-new trip to another place
      const parsedNew = parseTripPrompt(text);
      if (
        parsedNew.hasExplicitPlanIntent &&
        parsedNew.destination &&
        parsedNew.destination.toLowerCase() !== generatedTrip.destination.toLowerCase()
      ) {
        const nextPayload: GenerateItineraryPayload = {
          destination: parsedNew.destination,
          startDate: parsedNew.startDate,
          endDate: parsedNew.endDate,
          budget: parsedNew.budget,
          currency: parsedNew.currency,
          travelStyle: parsedNew.travelStyle,
          transport: parsedNew.transport,
          interests: parsedNew.interests,
          numTravelers: parsedNew.numTravelers,
          accommodationPreference: draftConfig.accommodationPreference,
        };
        setDraftConfig({
          ...nextPayload,
          numTravelers: parsedNew.numTravelers,
          accommodationPreference: draftConfig.accommodationPreference,
        });
        runTripGeneration(
          nextPayload,
          `I'll prepare a new ${parsedNew.durationDays}-day ${parsedNew.travelStyle} itinerary for ${parsedNew.destination} with verified attractions and synced map pins.`
        );
        return;
      }

      // General conversational turn with active trip context
      setIsChatBusy(true);
      try {
        const res = await chatApi.sendMessage(text, chatId, generatedTrip.id);
        setChatId(res.chatId);
        appendMessage({ role: "assistant", content: res.reply });
        if (res.action) {
          const modRes = await tripApi.modifyItinerary(generatedTrip.id, {
            user_message: text,
          });
          if (modRes.updated_trip) {
            setGeneratedTrip(toTrip(modRes.updated_trip as unknown as TripDto));
          }
        }
      } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : "Chat request failed.";
        appendMessage({ role: "assistant", content: `Unable to reach AI Chat: ${msg}` });
      } finally {
        setIsChatBusy(false);
      }
      return;
    }

    // Case 2: No trip generated yet — parse natural-language trip intent
    const parsed = parseTripPrompt(text, draftConfig);
    if (parsed.destination && parsed.hasExplicitPlanIntent) {
      const nextPayload: GenerateItineraryPayload = {
        destination: parsed.destination,
        startDate: parsed.startDate,
        endDate: parsed.endDate,
        budget: parsed.budget,
        currency: parsed.currency,
        travelStyle: parsed.travelStyle,
        transport: parsed.transport,
        interests: parsed.interests,
        numTravelers: parsed.numTravelers,
        accommodationPreference: draftConfig.accommodationPreference,
      };
      setDraftConfig({
        ...nextPayload,
        numTravelers: parsed.numTravelers,
        accommodationPreference: draftConfig.accommodationPreference,
      });

      // Best-effort record in chat history without blocking itinerary generation
      chatApi
        .sendMessage(text, chatId)
        .then((r) => setChatId(r.chatId))
        .catch(() => {});

      runTripGeneration(
        nextPayload,
        `I'll prepare a personalized ${parsed.durationDays}-day ${parsed.travelStyle} ${parsed.destination} itinerary with verified attractions, affordable restaurants, and realistic schedules.`
      );
      return;
    }

    // Destination missing — converse via real /chat/messages and guide user
    setIsChatBusy(true);
    try {
      const res = await chatApi.sendMessage(text, chatId);
      setChatId(res.chatId);
      appendMessage({
        role: "assistant",
        content: res.reply,
        followUpSuggestions: [
          "Plan a 3-day budget-friendly trip to Vizag at a relaxed pace.",
          "Plan a 3-day cultural trip to Hyderabad.",
        ],
      });
    } catch {
      appendMessage({
        role: "assistant",
        content:
          "Tell me which destination and how many days you'd like to travel (or open Trip setup above) so I can generate your verified itinerary and map!",
        followUpSuggestions: ["Plan a 3-day budget-friendly trip to Vizag at a relaxed pace."],
      });
    } finally {
      setIsChatBusy(false);
    }
  };

  const handleRegenerate = () => {
    const dest = generatedTrip?.destination || draftConfig.destination;
    if (!dest.trim()) return;
    runTripGeneration(
      { ...draftConfig, destination: dest },
      `Regenerating your ${dest} itinerary with updated preferences…`
    );
  };

  const handleNewTrip = () => {
    setGeneratedTrip(null);
    setGenerationError(null);
    setSelectedActivityKey(null);
    setActiveDayIndex(0);
    setMessages([]);
    setMobileTab("chat");
  };

  const days = generatedTrip?.days ?? [];
  const safeDayIndex = Math.min(Math.max(0, activeDayIndex), Math.max(0, days.length - 1));
  const activeDay = days[safeDayIndex];

  return (
    <div className="flex h-full w-full flex-col overflow-hidden bg-white dark:bg-ink-900">
      {/* Mobile view switcher (< md) + Tablet chat toggle (md..lg) */}
      <div className="flex shrink-0 items-center justify-between border-b border-ink-100 bg-white px-3 py-2 dark:border-ink-700 dark:bg-ink-900 lg:hidden">
        <div className="flex flex-1 gap-1 rounded-xl bg-ink-50 p-1 dark:bg-ink-800 md:hidden">
          {(
            [
              { id: "chat", label: "Chat", icon: MessageSquare },
              { id: "itinerary", label: "Itinerary", icon: ListTodo },
              { id: "map", label: "Map", icon: MapIcon },
            ] as const
          ).map((tab) => {
            const Icon = tab.icon;
            const active = mobileTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setMobileTab(tab.id)}
                className={`flex flex-1 items-center justify-center gap-1.5 rounded-lg py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? "bg-white text-brand-700 shadow-xs dark:bg-ink-900 dark:text-brand-400"
                    : "text-ink-500 hover:text-ink-900 dark:text-ink-400"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {tab.label}
              </button>
            );
          })}
        </div>

        {/* Tablet collapse chat button */}
        <div className="hidden md:flex lg:hidden items-center justify-between w-full">
          <button
            type="button"
            onClick={() => setTabletChatCollapsed((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-ink-100 bg-ink-50 px-2.5 py-1 text-xs font-medium text-ink-700 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-200"
          >
            {tabletChatCollapsed ? (
              <>
                <PanelLeftOpen className="h-3.5 w-3.5" />
                Show AI Chat
              </>
            ) : (
              <>
                <PanelLeftClose className="h-3.5 w-3.5" />
                Hide AI Chat
              </>
            )}
          </button>
          <span className="text-xs text-ink-400">
            {generatedTrip ? `${generatedTrip.destination} · ${days.length}d` : "SmartTrip AI Planner"}
          </span>
        </div>
      </div>

      {/* Desktop Trip Summary + Map Expand/Collapse Bar */}
      {generatedTrip && (
        <div className="hidden lg:flex shrink-0 items-center justify-between gap-4 border-b border-ink-100 bg-ink-50/70 px-4 py-2 text-xs dark:border-ink-700 dark:bg-ink-800/60">
          <div className="flex flex-wrap items-center gap-4 text-ink-600 dark:text-ink-300">
            <span className="font-semibold text-ink-900 dark:text-white">
              {generatedTrip.destination}
            </span>
            <span>
              Duration: <strong className="text-ink-900 dark:text-white">{days.length}d</strong>
            </span>
            <span>
              Activities:{" "}
              <strong className="text-ink-900 dark:text-white">{allActivities.length}</strong>
            </span>
            <span>
              Budget:{" "}
              <strong className="text-ink-900 dark:text-white">
                {generatedTrip.budget.toLocaleString()} {generatedTrip.currency}
              </strong>
            </span>
            <span>
              Est. Cost:{" "}
              <strong className="text-brand-700 dark:text-brand-300">
                {generatedTrip.costEstimateStatus === "unavailable" ||
                !(
                  typeof generatedTrip.estimatedTotalCost === "number" &&
                  Number.isFinite(generatedTrip.estimatedTotalCost) &&
                  generatedTrip.estimatedTotalCost > 0
                )
                  ? "Unavailable"
                  : `${generatedTrip.estimatedTotalCost.toLocaleString()} ${generatedTrip.currency}`}
              </strong>
            </span>
            <span className="capitalize">
              Style: <strong className="text-ink-900 dark:text-white">{generatedTrip.travelStyle}</strong>
            </span>
          </div>

          <button
            type="button"
            onClick={() => setMapExpanded((prev) => !prev)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-ink-200 bg-white px-2.5 py-1 font-medium text-ink-700 transition-colors hover:bg-ink-50 dark:border-ink-700 dark:bg-ink-900 dark:text-ink-200"
          >
            {mapExpanded ? (
              <>
                <Minimize2 className="h-3.5 w-3.5" aria-hidden="true" />
                Restore Panels
              </>
            ) : (
              <>
                <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
                Expand Map
              </>
            )}
          </button>
        </div>
      )}

      {/* Three-Panel Workspace (~27% Chat | ~32% Itinerary | ~41% Map on desktop) */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        {/* LEFT PANEL: AI Travel Chat */}
        <div
          className={`${
            mobileTab === "chat" ? "flex w-full" : "hidden"
          } ${
            tabletChatCollapsed ? "md:hidden" : "md:flex md:w-[32%]"
          } ${mapExpanded ? "lg:hidden" : "lg:flex lg:w-[27%] lg:min-w-[290px]"} h-full flex-col min-h-0`}
        >
          <PlannerChatPanel
            activeTrip={generatedTrip}
            messages={messages}
            isGenerating={isGenerating}
            generationComplete={generationComplete}
            generationError={generationError}
            isChatBusy={isChatBusy}
            draftConfig={draftConfig}
            onUpdateDraftConfig={setDraftConfig}
            onSendMessage={handleSendMessage}
            onGenerateFromConfig={(cfg) =>
              runTripGeneration(
                cfg,
                `I'll prepare a personalized ${cfg.travelStyle} itinerary for ${cfg.destination} with verified places and opening-hours checks.`
              )
            }
            onRegenerate={handleRegenerate}
            onNewTrip={handleNewTrip}
          />
        </div>

        {/* MIDDLE PANEL: Day-wise Itinerary & Recommendations */}
        <div
          className={`${
            mobileTab === "itinerary" ? "flex w-full" : "hidden"
          } md:flex ${
            tabletChatCollapsed ? "md:w-[46%]" : "md:w-[34%]"
          } lg:w-[32%] lg:min-w-[330px] h-full flex-col min-h-0`}
        >
          <PlannerItineraryPanel
            trip={generatedTrip}
            onTripUpdated={(updated) => setGeneratedTrip(updated)}
            isGenerating={isGenerating}
            generationError={generationError}
            activeDayIndex={safeDayIndex}
            onChangeDay={(idx) => {
              setActiveDayIndex(idx);
              setSelectedActivityKey(null);
            }}
            selectedActivityKey={selectedActivityKey}
            onSelectActivity={(key) => setSelectedActivityKey(key)}
            enrichedPlaces={enrichedPlaces}
            isEnriching={isEnriching}
            onQuickPrompt={handleSendMessage}
            onRegenerate={handleRegenerate}
          />
        </div>

        {/* RIGHT PANEL: Full-Height Interactive Map */}
        <div
          className={`${
            mobileTab === "map" ? "flex w-full" : "hidden"
          } md:flex flex-1 h-full min-h-0`}
        >
          <PlannerMapPanel
            destination={generatedTrip?.destination ?? (draftConfig.destination || null)}
            dayNumber={activeDay?.dayNumber ?? 1}
            activities={activeDay?.activities ?? []}
            enrichedPlaces={enrichedPlaces}
            dayOffset={dayOffsets[safeDayIndex] ?? 0}
            selectedActivityKey={selectedActivityKey}
            onSelectActivity={(key) => {
              setSelectedActivityKey(key);
              if (mobileTab === "map") {
                // Keep popup visible cleanly on map; user can tap Itinerary tab anytime
              }
            }}
          />
        </div>
      </div>
    </div>
  );
}
