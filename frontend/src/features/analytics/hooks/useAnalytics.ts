import { useQuery } from "@tanstack/react-query";
import { analyticsApi, personalizationApi } from "@/features/analytics/data/analyticsApi";

export function useAnalyticsDashboard() {
  return useQuery({
    queryKey: ["analytics", "dashboard"],
    queryFn: () => analyticsApi.getDashboard(),
    staleTime: 1000 * 60 * 5,
  });
}

export function useTravelTip() {
  return useQuery({
    queryKey: ["analytics", "travel-tip"],
    queryFn: () => analyticsApi.getTravelTip(),
    staleTime: 1000 * 60 * 10,
    retry: 0,
  });
}

export function useSCPMModelStatus() {
  return useQuery({
    queryKey: ["personalization", "model-status"],
    queryFn: () => personalizationApi.getModelStatus(),
    staleTime: 1000 * 60 * 2,
  });
}

export function useSCPMExplanation(enabled = true) {
  return useQuery({
    queryKey: ["personalization", "explanation"],
    queryFn: () => personalizationApi.getExplanation(),
    enabled,
    staleTime: 1000 * 60 * 2,
  });
}
