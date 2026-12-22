export const DIARY_CATEGORIES = [
  "Sightseeing",
  "Food",
  "Adventure",
  "Nature",
  "Religious & Spiritual",
  "Shopping",
  "Personal Experience",
  "Other",
] as const;

export type DiaryCategory = (typeof DIARY_CATEGORIES)[number];

export interface DiaryPhoto {
  photo_id?: string;
  url?: string;
  image_b64?: string;
  caption?: string;
  gemini_description?: string;
  added_at?: string;
}

export interface DiaryExpense {
  name: string;
  amount: number;
  currency: string;
}

export const DIARY_MOODS = [
  "Inspired",
  "Relaxed",
  "Adventurous",
  "Excited",
  "Grateful",
  "Tired",
] as const;

export interface DiaryEntry {
  id: string;
  entry_id?: string;
  trip_id: string;
  user_id: string;
  title: string;
  date: string; // YYYY-MM-DD
  time?: string;
  place_name?: string | null;
  category: string;
  description: string;
  photos: DiaryPhoto[];
  rating?: number | null;
  mood?: string | null;
  lat?: number | null;
  lon?: number | null;
  is_completed_activity?: boolean;
  places_visited: string[];
  notes: string[];
  expenses: DiaryExpense[];
  ratings: Record<string, number>;
  ai_story?: string | null;
  writing_style: string;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface CreateDiaryEntryPayload {
  title: string;
  date: string;
  time?: string;
  place_name?: string | null;
  category: string;
  description: string;
  photos: DiaryPhoto[];
  rating?: number | null;
  mood?: string | null;
  lat?: number | null;
  lon?: number | null;
  is_completed_activity?: boolean;
}

export interface UpdateDiaryEntryPayload {
  title?: string;
  date?: string;
  time?: string;
  place_name?: string | null;
  category?: string;
  description?: string;
  photos?: DiaryPhoto[];
  rating?: number | null;
  clear_rating?: boolean;
  mood?: string | null;
  lat?: number | null;
  lon?: number | null;
  is_completed_activity?: boolean;
}

export interface DiaryTripOption {
  id: string;
  destination: string;
  start_date: string;
  end_date: string;
  budget: number;
  currency: string;
  travel_style: string;
  is_saved: boolean;
  days: Array<{
    day_number: number;
    title?: string;
    activities?: Array<{
      id?: string;
      time?: string;
      title: string;
      category?: string;
      display_category?: string;
      location?: string;
      description?: string;
    }>;
  }>;
}

export interface DiarySummary {
  trip_id: string;
  destination: string;
  start_date: string;
  end_date: string;
  entry_count: number;
  places_visited_count: number;
  photos_count: number;
  average_rating?: number | null;
}

export type WritingStyle = "simple" | "journal" | "blog" | "emotional" | "summary" | "social";

export const WRITING_STYLES: { value: WritingStyle; label: string; description: string }[] = [
  { value: "simple", label: "Simple", description: "Clean and straightforward" },
  { value: "journal", label: "Personal Journal", description: "First-person reflection" },
  { value: "blog", label: "Travel Blog", description: "Engaging narrative with tips" },
  { value: "emotional", label: "Emotional", description: "Feelings and memories" },
  { value: "summary", label: "Short Summary", description: "Bullet points and highlights" },
  { value: "social", label: "Social Caption", description: "Perfect for Instagram" },
];

export interface TripStory {
  trip_id: string;
  title?: string;
  story?: string;
  content?: string;
  generated_at?: string;
  updated_at?: string;
}
