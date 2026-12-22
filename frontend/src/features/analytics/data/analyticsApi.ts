import { apiClient } from "@/core/api/apiClient";

export interface SCPMModelStatus {
  available: boolean;
  active?: boolean;
  status?: string;
  model_version?: string | null;
  sample_count?: number;
  positive_count?: number;
  negative_count?: number;
  accuracy?: number | null;
  baseline_accuracy?: number | null;
  f1?: number | null;
  trained_at?: string | null;
  records_since_last_train?: number;
  personalization_source?: string;
  error?: string;
}

export interface FeatureImportanceItem {
  feature: string;
  coefficient: number;
  direction: string;
}

export interface SCPMExplanationResponse {
  active: boolean;
  model_version?: string | null;
  sample_count: number;
  top_positive_features: FeatureImportanceItem[];
  top_negative_features: FeatureImportanceItem[];
  message: string;
}

export interface AnalyticsDashboardResult {
  user_id: string;
  travel_statistics: {
    total_trips_planned: number;
    total_destinations: number;
    total_days_planned: number;
    preference_match_pct?: number | null;
    preference_match_source?: string | null;
    distance_and_carbon_tracking: string;
  };
  budget_analysis: {
    total_budget_allocated: number;
    total_estimated_cost: number;
    savings_rate_pct: number | null;
    note: string;
    category_split: string;
  };
  declared_interests: string[];
  scif_status?: "active" | "initializing" | "ready";
  category_distribution?: Record<string, number>;
  destination_distribution?: Array<{ destination: string; trips: number; days: number }>;
  trips_over_time?: Array<{ month: string; trips: number; budget: number; estimated_cost: number }>;
  budget_vs_estimated?: Array<{
    destination: string;
    budget: number;
    estimated_cost: number;
    currency: string;
  }>;
  memory_evolution: {
    active_inferred_preferences: number;
    behavioral_feature_weights: Record<string, number>;
  };
  personalization_model: SCPMModelStatus;
  recommendation_accuracy: null;
  recommendation_accuracy_note: string;
}

export interface TravelTipWeather {
  condition?: string | null;
  temperature_c?: number | null;
  windspeed_kmh?: number | null;
}

export interface TravelTipResult {
  available: boolean;
  context_source: "upcoming_trip" | "recent_trip" | "scif_preference" | "none";
  context_label: string;
  destination: string | null;
  place_name: string | null;
  description: string;
  image_url: string | null;
  category: string | null;
  rating: number | null;
  opening_hours: string | null;
  address: string | null;
  weather: TravelTipWeather | null;
  provider: string | null;
}

export interface TrainResponse {
  trained: boolean;
  status: string;
  sample_count: number;
  positive_count: number;
  negative_count: number;
  accuracy: number | null;
  baseline_accuracy: number | null;
  f1: number | null;
  message: string;
}

export interface ModelStatusResponse {
  active: boolean;
  status: string;
  model_version: string;
  sample_count: number;
  positive_count: number;
  negative_count: number;
  accuracy: number | null;
  baseline_accuracy: number | null;
  precision: number | null;
  recall: number | null;
  f1: number | null;
  roc_auc: number | null;
  trained_at: string | null;
  last_updated: string;
  records_since_last_train: number;
  message: string;
}

export const analyticsApi = {
  async getDashboard(): Promise<AnalyticsDashboardResult> {
    const { data } = await apiClient.get<AnalyticsDashboardResult>("/analytics/dashboard");
    return data;
  },

  async getTravelTip(): Promise<TravelTipResult> {
    const { data } = await apiClient.get<TravelTipResult>("/analytics/travel-tip");
    return data;
  },

  getExportCsvUrl(): string {
    const baseUrl = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000/api/v1";
    return `${baseUrl}/analytics/export-csv`;
  },
};

export const personalizationApi = {
  async trainModel(force = false): Promise<TrainResponse> {
    const { data } = await apiClient.post<TrainResponse>("/personalization/train", { force });
    return data;
  },

  async getModelStatus(): Promise<ModelStatusResponse> {
    const { data } = await apiClient.get<ModelStatusResponse>("/personalization/model-status");
    return data;
  },

  async getExplanation(): Promise<SCPMExplanationResponse> {
    const { data } = await apiClient.get<SCPMExplanationResponse>("/personalization/explanation");
    return data;
  },
};

