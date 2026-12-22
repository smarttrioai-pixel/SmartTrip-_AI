import { apiClient } from "@/core/api/apiClient";

export interface LandmarkAnalysisResult {
  landmark_name: string | null;
  confidence: number;
  uncertain?: boolean;
  category: string;
  historical_background: string;
  architectural_highlights: string[];
  cultural_importance: string;
  photography_spots: string[];
  nearby_attractions: string[];
  thumbnail_url?: string;
  wikipedia_url?: string;
}

export interface LandmarkQAResponse {
  landmark_name: string;
  question: string;
  answer: string;
}

export interface TellMeMoreResult {
  place_name: string;
  verified_place?: {
    matched_place_name?: string | null;
    image_url?: string | null;
    address?: string | null;
    rating?: number | null;
    opening_hours?: string | null;
    category?: string | null;
    source?: string | null;
  } | null;
  wikipedia?: {
    title?: string;
    summary?: string;
    url?: string;
    thumbnail?: string | null;
  } | null;
  ai_narrative: string;
  has_verified_data: boolean;
}

export const exploreApi = {
  async analyzeLandmark(promptHint: string = "", imageB64?: string): Promise<LandmarkAnalysisResult> {
    const { data } = await apiClient.post<LandmarkAnalysisResult>("/explore/analyze-landmark", {
      prompt_hint: promptHint,
      image_b64: imageB64 ?? null,
    });
    return data;
  },

  async askQuestion(
    landmarkName: string,
    question: string,
    imageB64?: string
  ): Promise<LandmarkQAResponse> {
    const { data } = await apiClient.post<LandmarkQAResponse>("/explore/qa", {
      landmark_name: landmarkName,
      question,
      image_b64: imageB64 ?? null,
    });
    return data;
  },

  async tellMeMore(payload: {
    placeName: string;
    destination?: string;
    locationHint?: string;
    category?: string;
  }): Promise<TellMeMoreResult> {
    const { data } = await apiClient.post<TellMeMoreResult>("/explore/tell-me-more", {
      place_name: payload.placeName,
      destination: payload.destination ?? "",
      location_hint: payload.locationHint ?? "",
      category: payload.category ?? "",
    });
    return data;
  },
};
