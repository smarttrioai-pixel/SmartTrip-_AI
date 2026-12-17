import type { CognitiveTrace } from "@/features/itinerary/domain/scif-types";

export type { CognitiveTrace };

export interface Explanation {
  reasonText: string;
  budgetMatch: number;
  interestMatch: number;
  weatherMatch: number;      // mapped from weather_match
  contextScore: number;
  confidence: number;
  /** Personalization score from behavioral memory. Null on old trips. */
  personalizationScore?: number | null;
  personalizationSource?: string | null;
  scpmProbability?: number | null;
  baseRankingScore?: number | null;
  finalRankingScore?: number | null;
  scpmRankDirection?: "increased" | "decreased" | "unchanged" | null;
  unavailableFactors: string[]; // mapped from unavailable_factors
}


export interface VerificationInfo {
  provider: string;
  providerPlaceId?: string | null;
  locationVerified: boolean;
  identityVerified: boolean;
  tourismRelevanceVerified: boolean;
  operationalStatusVerified: boolean;
  verificationMethod: string;
  verificationConfidence: number;
  verificationBadge: string;
  lastVerifiedAt?: string | null;
}

export interface PlaceEnrichmentInline {
  found: boolean;
  matchedPlaceName?: string | null;
  imageUrl?: string | null;
  photoAttributions?: string[] | null;
  rating?: number | null;
  ratingScale?: string | null;
  reviewsCount?: number | null;
  address?: string | null;
  openingHours?: string | null;
  lat?: number | null;
  lon?: number | null;
  category?: string | null;
  source?: string | null;
  sourceId?: string | null;
  phoneNumber?: string | null;
  priceRange?: string | null;
  website?: string | null;
  googleMapsUrl?: string | null;
  verified?: boolean | null;
  verification?: VerificationInfo | null;
  tourismTier?: string | null;
  tourismScore?: number | null;
}

export interface ActivityAlternative {
  place_id: string;
  title: string;
  description: string;
  category: string;
  location: string;
  lat?: number | null;
  lon?: number | null;
  distance_meters?: number | null;
  estimated_cost: number;
  duration_minutes?: number | null;
  opening_status?: string | null;
  rating?: number | null;
  reason: string;
  preference_match?: number | null;
}

export interface Activity {
  id?: string | null;
  time: string;
  title: string;
  description: string;
  location: string;
  estimatedCost: number;
  category?: string | null;
  displayCategory?: string | null;
  reason?: string | null;
  mealType?: string | null;
  foodQuery?: string | null;
  explanation: Explanation | null;
  // Inline place data returned directly from trip generate endpoint
  placeEnrichment?: PlaceEnrichmentInline | null;
  // SCIF Pass 2 rejection (from backend)
  scifRejected?: boolean | null;
  scifRejectionReason?: string | null;
  // Google/Geoapify verification data (from backend Activity schema)
  verified?: boolean | null;
  verification?: VerificationInfo | null;
  placeProvider?: string | null;    // "google" | "geoapify"
  placeId?: string | null;          // Google place_id
  rating?: number | null;           // 0-5 Google rating
  userRatingsTotal?: number | null; // Google review count
  slotIntent?: string | null;       // AI-generated intent before enrichment
  placeTypes?: string[] | null;
  phoneNumber?: string | null;
  priceRange?: string | null;
  photoAttributions?: string[] | null;
  tourismTier?: string | null;
  tourismScore?: number | null;
  website?: string | null;
  googleMapsUrl?: string | null;
  businessStatus?: string | null;
  duration_minutes?: number | null;
  travel_time_minutes?: number | null;
  travel_mode?: string | null;
  arrivalTime?: string | null;
  departureTime?: string | null;
  openingHours?: string | null;
  availabilityStatus?: string | null;
  availabilityNote?: string | null;
  booking_required?: boolean;
  weather_suitability?: string | null;
  liked?: boolean | null;
  disliked?: boolean | null;
  user_feedback?: string | null;
  alternatives?: ActivityAlternative[] | null;
}

export interface DayPlan {
  dayNumber: number;
  title: string;
  activities: Activity[];
}

export interface Trip {
  id: string;
  destination: string;
  startDate: string;
  endDate: string;
  budget: number;
  currency: string;
  travelStyle: string;
  days: DayPlan[];
  estimatedTotalCost: number;
  costEstimateStatus?: "estimated" | "approximate" | "unavailable";
  costEstimateNote?: string | null;
  isSaved: boolean;
  // SCIF cognitive trace — present on newly generated trips, null on old ones
  cognitiveTrace: CognitiveTrace | null;
}

export interface GenerateItineraryPayload {
  destination: string;
  startDate: string;
  endDate: string;
  budget: number;
  currency: string;
  travelStyle: string;
  interests: string[];
  transport: string;
  numTravelers?: number;
  accommodationPreference?: string;
  startingLocation?: string;
  foodPreference?: string;
}

export interface ModifyItineraryRequest {
  user_message: string;
}

export interface ModifyItineraryResponse {
  success: boolean;
  message: string;
  updated_trip?: Trip | null;
  conflict?: string | null;
  plan?: Record<string, unknown>;
}

export interface AlternativesResponse {
  activity_id: string;
  alternatives: ActivityAlternative[];
}

export interface ReplaceActivityRequest {
  activity_id: string;
  day_number: number;
  place_id: string;
  alternative_title: string;
}

export interface MoveActivityRequest {
  activity_id: string;
  from_day: number;
  to_day: number;
  new_time: string;
}

export interface ReorderRequest {
  day_number: number;
  ordered_activity_ids: string[];
}
