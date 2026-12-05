import { apiClient, resolveBackendAssetUrl } from "@/core/api/apiClient";
import type { VerificationInfo } from "@/features/itinerary/domain/types";
import type { EnrichPlaceInput, PlaceEnrichment } from "@/features/places/domain/types";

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

interface PlaceEnrichmentResultDto {
  found: boolean;
  matched_place_name: string | null;
  image_url: string | null;
  photo_attributions?: string[] | null;
  rating: number | null;
  rating_scale: string | null;
  reviews_count: number | null;
  reviews_count_note: string | null;
  category: string | null;
  address: string | null;
  opening_hours: string | null;
  opening_hours_note: string | null;
  estimated_ticket_price: number | null;
  estimated_ticket_price_note: string | null;
  lat: number | null;
  lon: number | null;
  wikipedia_summary: string | null;
  phone_number?: string | null;
  price_range?: string | null;
  website?: string | null;
  google_maps_url?: string | null;
  verified?: boolean | null;
  verification?: VerificationInfoDto | null;
  /** Primary: "google"; secondary location fallback: "geoapify" */
  source: string | null;
  /** Provider place_id for deduplication and debugging */
  source_id: string | null;
}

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

function toEnrichment(dto: PlaceEnrichmentResultDto): PlaceEnrichment {
  return {
    found: dto.found,
    matchedPlaceName: dto.matched_place_name,
    imageUrl: resolveBackendAssetUrl(dto.image_url),
    photoAttributions: dto.photo_attributions ?? null,
    rating: dto.rating,
    ratingScale: dto.rating_scale,
    reviewsCount: dto.reviews_count,
    reviewsCountNote: dto.reviews_count_note,
    category: dto.category,
    address: dto.address,
    openingHours: dto.opening_hours,
    openingHoursNote: dto.opening_hours_note,
    estimatedTicketPrice: dto.estimated_ticket_price,
    estimatedTicketPriceNote: dto.estimated_ticket_price_note,
    lat: dto.lat,
    lon: dto.lon,
    wikipediaSummary: dto.wikipedia_summary,
    phoneNumber: dto.phone_number ?? null,
    priceRange: dto.price_range ?? null,
    website: dto.website ?? null,
    googleMapsUrl: dto.google_maps_url ?? null,
    verified: dto.verified ?? null,
    verification: toVerificationInfo(dto.verification),
    source: dto.source,
    sourceId: dto.source_id,
  };
}

export const placesApi = {
  async enrichPlaces(destination: string, places: EnrichPlaceInput[]): Promise<PlaceEnrichment[]> {
    if (places.length === 0) return [];
    const { data } = await apiClient.post<{ results: PlaceEnrichmentResultDto[] }>("/places/enrich", {
      destination,
      places: places.map((p) => ({
        title: p.title,
        location_hint: p.locationHint,
        category: p.category,
        meal_type: p.mealType,
        food_query: p.foodQuery,
      })),
    });
    return data.results.map(toEnrichment);
  },
};
