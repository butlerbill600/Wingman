export type Role = "user" | "assistant" | "system";
export type MemoryName = "memory" | "style_profile";

export interface ChatMessage {
  role: Role;
  content: string;
}

export interface ConversationSummary {
  id: string;
  title: string;
  model: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface ConversationDetail extends ConversationSummary {
  messages: ChatMessage[];
}

export interface HealthStatus {
  ok: boolean;
  ollama_reachable: boolean;
  model: string;
  model_available: boolean;
  embed_model?: string;
  embed_model_available?: boolean;
  installed_models: string[];
  ollama_base_url: string;
  error: string | null;
}

export interface MemoryDocument {
  name: MemoryName;
  filename: string;
  content: string;
  updated_at: string;
  backup_path?: string | null;
  indexed?: boolean;
  index_warning?: string | null;
}

export interface SearchResult {
  path: string;
  chunk_index: number;
  content: string;
  distance: number;
  score: number;
}

export interface RebuildIndexResult {
  indexed_files: number;
  skipped_files: number;
  removed_files: number;
  total_chunks: number;
}

export interface StreamCallbacks {
  onMeta: (data: { conversation_id: string; model: string }) => void;
  onDelta: (content: string) => void;
  onDone: (data: {
    conversation_id: string;
    title?: string;
    path?: string;
    model?: string;
  }) => void;
  onError: (message: string) => void;
}
