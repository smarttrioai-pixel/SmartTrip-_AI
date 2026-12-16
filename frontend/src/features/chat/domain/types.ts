export type MessageRole = "user" | "assistant";
export type ChatMode = "general" | "trip_assistant" | "trip_modification";

export interface ModificationCandidatePlace {
  id?: string;
  title: string;
  place_id?: string | null;
  description?: string | null;
  location?: string | null;
  category?: string | null;
  estimated_cost?: number;
  rating?: number | null;
  user_ratings_total?: number | null;
  opening_hours?: string | null;
  verified?: boolean;
  place_provider?: string | null;
  place_enrichment?: {
    image_url?: string | null;
    address?: string | null;
    opening_hours?: string | null;
    rating?: number | null;
  } | null;
}

export interface ModificationProposal {
  requires_confirmation: boolean;
  proposal_id?: string;
  trip_id: string;
  destination?: string;
  action: "add_activity" | "replace_activity" | "remove_activity" | "move_activity" | "modify_day" | string;
  target_day: number;
  to_day?: number;
  target_activity_id?: string | null;
  target_activity_title?: string | null;
  new_time?: string | null;
  summary: string;
  candidate_place?: ModificationCandidatePlace | null;
  schedule_warning?: string | null;
  status?: "pending" | "confirmed" | "discarded";
}

export interface ChatMessage {
  role: MessageRole;
  content: string;
  action?: ModificationProposal | null;
}

export interface ChatSummary {
  id: string;
  title: string;
  trip_id?: string | null;
  trip_title?: string | null;
  mode?: ChatMode;
  pinned?: boolean;
  archived?: boolean;
  message_count?: number;
  updated_at?: string | null;
  last_message_preview?: string | null;
}

export interface UpdateChatPayload {
  title?: string;
  pinned?: boolean;
  archived?: boolean;
  trip_id?: string | null;
  trip_title?: string | null;
  clear_trip?: boolean;
  mode?: ChatMode;
}

export interface ConfirmModificationPayload {
  trip_id: string;
  proposal: ModificationProposal;
  chat_id?: string | null;
}

export interface ConfirmModificationResult {
  success: boolean;
  message: string;
  updated_trip?: Record<string, unknown> | null;
  conflict?: string | null;
}
