import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { diaryApi } from "../data/diaryApi";
import type {
  CreateDiaryEntryPayload,
  UpdateDiaryEntryPayload,
  WritingStyle,
} from "../domain/types";

export function useDiaryTrips() {
  return useQuery({
    queryKey: ["diary", "trips"],
    queryFn: diaryApi.listDiaryTrips,
    staleTime: 60 * 1000,
  });
}

export function useRemoveDiaryTrip() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (tripId: string) => diaryApi.removeTripFromDiary(tripId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", "trips"] });
    },
  });
}

export function useDiarySummary(tripId: string) {
  return useQuery({
    queryKey: ["diary", tripId, "summary"],
    queryFn: () => diaryApi.getSummary(tripId),
    enabled: Boolean(tripId),
  });
}

export function useDiaryEntries(tripId: string) {
  return useQuery({
    queryKey: ["diary", tripId, "entries"],
    queryFn: () => diaryApi.getEntries(tripId),
    enabled: Boolean(tripId),
  });
}

export function useCreateDiaryEntry(tripId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: CreateDiaryEntryPayload) => diaryApi.createEntry(tripId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", tripId] });
    },
  });
}

export function useUpdateDiaryEntry(tripId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ entryId, updates }: { entryId: string; updates: UpdateDiaryEntryPayload }) =>
      diaryApi.updateEntry(tripId, entryId, updates),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", tripId] });
    },
  });
}

export function useDeleteDiaryEntry(tripId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (entryId: string) => diaryApi.deleteEntry(tripId, entryId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", tripId] });
    },
  });
}

export function useUploadDiaryPhotos(tripId: string) {
  return useMutation({
    mutationFn: (files: File[]) => diaryApi.uploadPhotos(tripId, files),
  });
}

export function useAddNote(tripId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ entryId, note }: { entryId: string; note: string }) => diaryApi.addNote(tripId, entryId, note),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", tripId] });
    },
  });
}

export function useAddExpense(tripId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ entryId, name, amount, currency }: { entryId: string; name: string; amount: number; currency: string }) =>
      diaryApi.addExpense(tripId, entryId, name, amount, currency),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", tripId] });
    },
  });
}

export function useAddPlace(tripId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ entryId, place }: { entryId: string; place: string }) => diaryApi.addPlace(tripId, entryId, place),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", tripId] });
    },
  });
}

export function useAddPhoto(tripId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ entryId, file }: { entryId: string; file: File }) => diaryApi.addPhoto(tripId, entryId, file),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", tripId] });
    },
  });
}

export function useGenerateDayStory(tripId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ entryId, style }: { entryId: string; style: WritingStyle }) => diaryApi.generateStory(tripId, entryId, style),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", tripId] });
    },
  });
}

export function useGenerateTripStory(tripId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => diaryApi.generateTripStory(tripId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["diary", tripId] });
    },
  });
}

export function useTripStory(tripId: string) {
  return useQuery({
    queryKey: ["diary", tripId, "story"],
    queryFn: () => diaryApi.getTripStory(tripId),
    enabled: Boolean(tripId),
  });
}
