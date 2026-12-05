import type { VerificationInfo } from "@/features/itinerary/domain/types";

export interface PlaceEnrichment {
  found: boolean;
  matchedPlaceName: string | null;
  imageUrl: string | null;
  photoAttributions?: string[] | null;
  rating: number | null;
  ratingScale: string | null;
  reviewsCount: number | null;
  reviewsCountNote: string | null;
  category: string | null;
  address: string | null;
  openingHours: string | null;
  openingHoursNote: string | null;
  estimatedTicketPrice: number | null;
  estimatedTicketPriceNote: string | null;
  lat: number | null;
  lon: number | null;
  wikipediaSummary: string | null;
  phoneNumber?: string | null;
  priceRange?: string | null;
  website?: string | null;
  googleMapsUrl?: string | null;
  verified?: boolean | null;
  verification?: VerificationInfo | null;
  /** Primary: "google"; secondary location fallback: "geoapify" */
  source: string | null;
  /** Provider place_id for deduplication and debugging */
  sourceId: string | null;
}

export interface EnrichPlaceInput {
  title: string;
  locationHint: string;
  category?: string;
  mealType?: string;
  foodQuery?: string;
}
