export type Role = "user" | "assistant" | "system";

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
  installed_models: string[];
  ollama_base_url: string;
  error: string | null;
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
