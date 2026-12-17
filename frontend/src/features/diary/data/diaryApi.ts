import { apiClient } from "@/core/api/apiClient";
import type {
  CreateDiaryEntryPayload,
  DiaryEntry,
  DiaryPhoto,
  DiarySummary,
  DiaryTripOption,
  TripStory,
  UpdateDiaryEntryPayload,
  WritingStyle,
} from "../domain/types";

export const diaryApi = {
  listDiaryTrips: async (): Promise<DiaryTripOption[]> => {
    const { data } = await apiClient.get<DiaryTripOption[]>("/diary/trips");
    return data;
  },

  removeTripFromDiary: async (tripId: string): Promise<void> => {
    await apiClient.post(`/diary/trips/${tripId}/remove`);
  },

  getSummary: async (tripId: string): Promise<DiarySummary> => {
    const { data } = await apiClient.get<DiarySummary>(`/diary/${tripId}/summary`);
    return data;
  },

  getEntries: async (tripId: string): Promise<DiaryEntry[]> => {
    const { data } = await apiClient.get<DiaryEntry[]>(`/diary/${tripId}/entries`);
    return data;
  },

  createEntry: async (tripId: string, payload: CreateDiaryEntryPayload): Promise<DiaryEntry> => {
    const { data } = await apiClient.post<DiaryEntry>(`/diary/${tripId}/entries`, payload);
    return data;
  },

  updateEntry: async (
    tripId: string,
    entryId: string,
    updates: UpdateDiaryEntryPayload
  ): Promise<DiaryEntry> => {
    const { data } = await apiClient.put<DiaryEntry>(`/diary/${tripId}/entries/${entryId}`, updates);
    return data;
  },

  deleteEntry: async (tripId: string, entryId: string): Promise<void> => {
    await apiClient.delete(`/diary/${tripId}/entries/${entryId}`);
  },

  uploadPhotos: async (tripId: string, files: File[]): Promise<DiaryPhoto[]> => {
    const form = new FormData();
    files.forEach((file) => form.append("files", file));
    const { data } = await apiClient.post<DiaryPhoto[]>(
      `/diary/${tripId}/photos/upload`,
      form,
      { headers: { "Content-Type": "multipart/form-data" } }
    );
    return data;
  },

  addNote: async (tripId: string, entryId: string, note: string): Promise<DiaryEntry> => {
    const { data } = await apiClient.post<DiaryEntry>(`/diary/${tripId}/entries/${entryId}/note`, { note });
    return data;
  },

  addExpense: async (
    tripId: string,
    entryId: string,
    name: string,
    amount: number,
    currency: string
  ): Promise<DiaryEntry> => {
    const { data } = await apiClient.post<DiaryEntry>(`/diary/${tripId}/entries/${entryId}/expense`, {
      name,
      amount,
      currency,
    });
    return data;
  },

  addPlace: async (tripId: string, entryId: string, place: string): Promise<DiaryEntry> => {
    const { data } = await apiClient.post<DiaryEntry>(`/diary/${tripId}/entries/${entryId}/place`, { place });
    return data;
  },

  addPhoto: async (tripId: string, entryId: string, file: File): Promise<DiaryEntry> => {
    const form = new FormData();
    form.append("file", file);
    const { data } = await apiClient.post<DiaryEntry>(
      `/diary/${tripId}/entries/${entryId}/photo`,
      form,
      { headers: { "Content-Type": "multipart/form-data" } }
    );
    return data;
  },

  generateStory: async (
    tripId: string,
    entryId: string,
    writing_style: WritingStyle = "journal"
  ): Promise<DiaryEntry> => {
    const { data } = await apiClient.post<DiaryEntry>(`/diary/${tripId}/entries/${entryId}/generate`, {
      writing_style,
    });
    return data;
  },

  getTripStory: async (tripId: string): Promise<TripStory | null> => {
    try {
      const { data } = await apiClient.get<TripStory>(`/diary/${tripId}/story`);
      return data;
    } catch {
      return null;
    }
  },

  generateTripStory: async (tripId: string): Promise<TripStory> => {
    const { data } = await apiClient.post<TripStory>(`/diary/${tripId}/story/generate`);
    return data;
  },

  exportPdf: async (tripId: string, destination?: string): Promise<void> => {
    const response = await apiClient.get<Blob>(`/diary/${tripId}/export-pdf`, {
      responseType: "blob",
    });
    const blob = new Blob([response.data], { type: "application/pdf" });
    const url = window.URL.createObjectURL(blob);
    const slug = (destination || tripId)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "");
    const link = document.createElement("a");
    link.href = url;
    link.download = `SmartTrip_Diary_${slug || tripId}.pdf`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.URL.revokeObjectURL(url);
  },
};
