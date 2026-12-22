import { apiClient, resolveBackendAssetUrl } from "@/core/api/apiClient";
import type {
  GenerateItineraryPayload,
  Trip,
  PlaceEnrichmentInline,
  VerificationInfo,
  ModifyItineraryRequest,
  ModifyItineraryResponse,
  AlternativesResponse,
  ReplaceActivityRequest,
  MoveActivityRequest,
  ReorderRequest,
} from "@/features/itinerary/domain/types";
import type { CognitiveTrace } from "@/features/itinerary/domain/scif-types";

// ─── Wire-format DTOs (snake_case, exactly as backend sends) ────────────────

interface ExplanationDto {
  reason_text: string;
  budget_match: number;
  interest_match: number;
  weather_match?: number;
  context_score: number;
  confidence: number;
  personalization_score?: number | null;
  personalization_source?: string | null;
  scpm_probability?: number | null;
  base_ranking_score?: number | null;
  final_ranking_score?: number | null;
  scpm_rank_direction?: "increased" | "decreased" | "unchanged" | null;
  unavailable_factors?: string[];
}

interface VerificationInfoDto {
  provider: string;
  provider_place_id?: string | null;
  location_verified: boolean;
  identity_verified: boolean;
  tourism_relevance_verified: boolean;
  operational_status_verified: boolean;
  verification_method: string;
  verification_confidence: number;
  verification_badge: string;
  last_verified_at?: string | null;
}

interface PlaceEnrichmentDto {
  found: boolean;
  matched_place_name?: string | null;
  image_url?: string | null;
  photo_attributions?: string[] | null;
  rating?: number | null;
  rating_scale?: string | null;
  reviews_count?: number | null;
  address?: string | null;
  opening_hours?: string | null;
  lat?: number | null;
  lon?: number | null;
  category?: string | null;
  source?: string | null;
  source_id?: string | null;
  phone_number?: string | null;
  price_range?: string | null;
  website?: string | null;
  google_maps_url?: string | null;
  verified?: boolean | null;
  verification?: VerificationInfoDto | null;
  tourism_tier?: string | null;
  tourism_score?: number | null;
}

interface ActivityDto {
  id?: string | null;
  time: string;
  title: string;
  description: string;
  location: string;
  estimated_cost: number;
  category?: string | null;
  display_category?: string | null;
  reason?: string | null;
  meal_type?: string | null;
  food_query?: string | null;
  explanation: ExplanationDto | null;
  place_enrichment?: PlaceEnrichmentDto | null;
  scif_rejected?: boolean | null;
  scif_rejection_reason?: string | null;
  verified?: boolean | null;
  verification?: VerificationInfoDto | null;
  place_provider?: string | null;
  place_id?: string | null;
  rating?: number | null;
  user_ratings_total?: number | null;
  slot_intent?: string | null;
  place_types?: string[] | null;
  phone_number?: string | null;
  price_range?: string | null;
  photo_attributions?: string[] | null;
  tourism_tier?: string | null;
  tourism_score?: number | null;
  website?: string | null;
  google_maps_url?: string | null;
  business_status?: string | null;
  arrival_time?: string | null;
  departure_time?: string | null;
  opening_hours?: string | null;
  availability_status?: string | null;
  availability_note?: string | null;
  duration_minutes?: number | null;
  travel_time_minutes?: number | null;
  travel_mode?: string | null;
}

interface DayPlanDto {
  day_number: number;
  title: string;
  activities: ActivityDto[];
}

export interface TripDto {
  id: string;
  destination: string;
  start_date: string;
  end_date: string;
  budget: number;
  currency: string;
  travel_style: string;
  days: DayPlanDto[];
  estimated_total_cost: number;
  cost_estimate_status?: "estimated" | "approximate" | "unavailable";
  cost_estimate_note?: string | null;
  is_saved: boolean;
  cognitive_trace?: CognitiveTrace | null;
}

// ─── Mapping helpers ─────────────────────────────────────────────────────────

function toVerificationInfo(dto?: VerificationInfoDto | null): VerificationInfo | null {
  if (!dto) return null;
  return {
    provider: dto.provider,
    providerPlaceId: dto.provider_place_id ?? null,
    locationVerified: Boolean(dto.location_verified),
    identityVerified: Boolean(dto.identity_verified),
    tourismRelevanceVerified: Boolean(dto.tourism_relevance_verified),
    operationalStatusVerified: Boolean(dto.operational_status_verified),
    verificationMethod: dto.verification_method,
    verificationConfidence: Number(dto.verification_confidence ?? 0),
    verificationBadge: dto.verification_badge,
    lastVerifiedAt: dto.last_verified_at ?? null,
  };
}

function toPlaceEnrichment(dto: PlaceEnrichmentDto): PlaceEnrichmentInline {
  return {
    found: dto.found,
    matchedPlaceName: dto.matched_place_name,
    imageUrl: resolveBackendAssetUrl(dto.image_url),
    photoAttributions: dto.photo_attributions ?? null,
    rating: dto.rating,
    ratingScale: dto.rating_scale,
    reviewsCount: dto.reviews_count,
    address: dto.address,
    openingHours: dto.opening_hours,
    lat: dto.lat,
    lon: dto.lon,
    category: dto.category,
    source: dto.source,
    sourceId: dto.source_id,
    phoneNumber: dto.phone_number ?? null,
    priceRange: dto.price_range ?? null,
    website: dto.website,
    googleMapsUrl: dto.google_maps_url,
    verified: dto.verified ?? null,
    verification: toVerificationInfo(dto.verification),
    tourismTier: dto.tourism_tier ?? null,
    tourismScore: dto.tourism_score ?? null,
  };
}

export function toTrip(dto: TripDto): Trip {
  const numericCost =
    typeof dto.estimated_total_cost === "number" && Number.isFinite(dto.estimated_total_cost)
      ? dto.estimated_total_cost
      : 0;
  return {
    id: dto.id,
    destination: dto.destination,
    startDate: dto.start_date,
    endDate: dto.end_date,
    budget: dto.budget,
    currency: dto.currency,
    travelStyle: dto.travel_style,
    estimatedTotalCost: numericCost,
    costEstimateStatus: dto.cost_estimate_status ?? (numericCost > 0 ? "estimated" : "unavailable"),
    costEstimateNote: dto.cost_estimate_note ?? null,
    isSaved: dto.is_saved,
    cognitiveTrace: dto.cognitive_trace ?? null,
    days: dto.days.map((day) => ({
      dayNumber: day.day_number,
      title: day.title,
      activities: day.activities.map((a) => ({
        id: a.id ?? null,
        time: a.time,
        title: a.title,
        description: a.description,
        location: a.location,
        estimatedCost: a.estimated_cost,
        category: a.category,
        displayCategory: a.display_category ?? null,
        reason: a.reason,
        mealType: a.meal_type,
        foodQuery: a.food_query,
        explanation: a.explanation
          ? {
              reasonText: a.explanation.reason_text,
              budgetMatch: a.explanation.budget_match,
              interestMatch: a.explanation.interest_match,
              weatherMatch: a.explanation.weather_match ?? 0,
              contextScore: a.explanation.context_score,
              confidence: a.explanation.confidence,
              personalizationScore: a.explanation.personalization_score ?? null,
              personalizationSource: a.explanation.personalization_source ?? null,
              scpmProbability: a.explanation.scpm_probability ?? null,
              baseRankingScore: a.explanation.base_ranking_score ?? null,
              finalRankingScore: a.explanation.final_ranking_score ?? null,
              scpmRankDirection: a.explanation.scpm_rank_direction ?? null,
              unavailableFactors: a.explanation.unavailable_factors ?? [],
            }
          : null,
        placeEnrichment: a.place_enrichment
          ? toPlaceEnrichment(a.place_enrichment)
          : null,
        scifRejected: a.scif_rejected,
        scifRejectionReason: a.scif_rejection_reason,
        verified: a.verified,
        verification: toVerificationInfo(a.verification),
        placeProvider: a.place_provider,
        placeId: a.place_id,
        rating: a.rating,
        userRatingsTotal: a.user_ratings_total,
        slotIntent: a.slot_intent,
        placeTypes: a.place_types,
        phoneNumber: a.phone_number ?? null,
        priceRange: a.price_range ?? null,
        photoAttributions: a.photo_attributions ?? null,
        tourismTier: a.tourism_tier ?? null,
        tourismScore: a.tourism_score ?? null,
        arrivalTime: a.arrival_time ?? null,
        departureTime: a.departure_time ?? null,
        openingHours: a.opening_hours ?? null,
        availabilityStatus: a.availability_status ?? null,
        availabilityNote: a.availability_note ?? null,
        duration_minutes: a.duration_minutes ?? null,
        travel_time_minutes: a.travel_time_minutes ?? null,
        travel_mode: a.travel_mode ?? null,
        website: a.website,
        googleMapsUrl: a.google_maps_url,
        businessStatus: a.business_status,
      })),
    })),
  };
}

// ─── API surface ──────────────────────────────────────────────────────────────

export const tripApi = {
  async generate(payload: GenerateItineraryPayload): Promise<Trip> {
    const { data } = await apiClient.post<TripDto>("/trips/generate", {
      destination: payload.destination,
      start_date: payload.startDate,
      end_date: payload.endDate,
      budget: payload.budget,
      currency: payload.currency,
      travel_style: payload.travelStyle,
      interests: payload.interests,
      transport: payload.transport,
      ...(payload.numTravelers ? { num_travelers: payload.numTravelers } : {}),
      ...(payload.accommodationPreference
        ? { accommodation_preference: payload.accommodationPreference }
        : {}),
      ...(payload.startingLocation ? { starting_location: payload.startingLocation } : {}),
      ...(payload.foodPreference ? { food_preference: payload.foodPreference } : {}),
    });
    return toTrip(data);
  },

  async list(savedOnly = false, options?: { limit?: number; offset?: number }): Promise<Trip[]> {
    const { data } = await apiClient.get<TripDto[]>("/trips", {
      params: {
        saved_only: savedOnly,
        ...(options?.limit !== undefined ? { limit: options.limit } : {}),
        ...(options?.offset !== undefined ? { offset: options.offset } : {}),
      },
    });
    return data.map(toTrip);
  },

  async setSaved(tripId: string, isSaved: boolean): Promise<void> {
    await apiClient.patch(`/trips/${tripId}/save`, { is_saved: isSaved });
  },

  async remove(tripId: string): Promise<void> {
    await apiClient.delete(`/trips/${tripId}`);
  },

  async duplicate(tripId: string): Promise<Trip> {
    const { data } = await apiClient.post<TripDto>(`/trips/${tripId}/duplicate`);
    return toTrip(data);
  },

  async downloadPdf(tripId: string, destination: string): Promise<void> {
    const { data } = await apiClient.get<Blob>(`/trips/${tripId}/export-pdf`, {
      responseType: "blob",
    });
    const url = URL.createObjectURL(data);
    const a = document.createElement("a");
    a.href = url;
    const slug = destination.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
    a.download = `SmartTrip-${slug || tripId}.pdf`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  async modifyItinerary(
    tripId: string,
    payload: ModifyItineraryRequest
  ): Promise<ModifyItineraryResponse> {
    const { data } = await apiClient.post<ModifyItineraryResponse>(`/trips/${tripId}/modify`, payload);
    return data;
  },

  async getAlternatives(
    tripId: string,
    activityId: string,
    dayNumber: number
  ): Promise<AlternativesResponse> {
    const { data } = await apiClient.get<AlternativesResponse>(
      `/trips/${tripId}/activities/${activityId}/alternatives`,
      { params: { day_number: dayNumber } }
    );
    return data;
  },

  async replaceActivity(
    tripId: string,
    activityId: string,
    payload: ReplaceActivityRequest
  ): Promise<ModifyItineraryResponse> {
    const { data } = await apiClient.post<ModifyItineraryResponse>(
      `/trips/${tripId}/activities/${activityId}/replace`,
      payload
    );
    return data;
  },

  async moveActivity(
    tripId: string,
    activityId: string,
    payload: MoveActivityRequest
  ): Promise<ModifyItineraryResponse> {
    const { data } = await apiClient.post<ModifyItineraryResponse>(
      `/trips/${tripId}/activities/${activityId}/move`,
      payload
    );
    return data;
  },

  async removeActivity(
    tripId: string,
    activityId: string,
    dayNumber: number
  ): Promise<ModifyItineraryResponse> {
    const { data } = await apiClient.delete<ModifyItineraryResponse>(
      `/trips/${tripId}/activities/${activityId}`,
      { params: { day_number: dayNumber } }
    );
    return data;
  },

  async reorderActivities(
    tripId: string,
    payload: ReorderRequest
  ): Promise<ModifyItineraryResponse> {
    const { data } = await apiClient.post<ModifyItineraryResponse>(
      `/trips/${tripId}/activities/reorder`,
      payload
    );
    return data;
  },
};
