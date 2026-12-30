export type Role = "user" | "assistant" | "system";
export type MemoryName = "memory" | "style_profile";
export type WatchState = "stopped" | "watching" | "paused";
export type AttachmentKind = "text" | "document" | "image" | "video" | "binary";

export interface AttachmentMeta {
  id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  kind: AttachmentKind;
  stored_path: string;
  created_at: string;
  extraction_note?: string | null;
  truncated?: boolean;
  editable: boolean;
  has_extracted_text?: boolean;
  previewUrl?: string;
}

export interface PendingAttachment {
  localId: string;
  file: File;
  previewUrl?: string;
  status: "uploading" | "ready" | "error";
  meta?: AttachmentMeta;
  error?: string;
}

export interface EditProposalInput {
  attachment_id: string;
  summary: string;
  proposed_content: string;
}

export interface EditProposalResponse {
  attachment_id: string;
  original_filename: string;
  original_path: string;
  copy_filename: string;
  copy_path: string;
  diff: string;
  proposed_content: string;
  summary: string;
}

export interface ApplyEditResponse {
  attachment_id: string;
  original_filename: string;
  original_path: string;
  original_created_at: string;
  copy_id: string;
  copy_filename: string;
  copy_path: string;
  created_at: string;
  summary: string;
}

export interface ChatMessage {
  role: Role;
  content: string;
  attachments?: AttachmentMeta[];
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
  gemini_configured?: boolean;
  gemini_model?: string;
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

export interface DisplayInfo {
  index: number;
  id: string;
  name: string;
  width: number;
  height: number;
  primary: boolean;
}

export interface WatchStatus {
  state: WatchState;
  region: string | null;
  display_index?: number | null;
  interval_seconds: number;
  idle_timeout_seconds: number;
  last_capture_at: string | null;
  last_hash: string | null;
  unchanged_seconds: number;
  idle_prompted: boolean;
  latest_observation: string | null;
  has_frame: boolean;
  error: string | null;
}

export interface RedactionItem {
  category: string;
  count: number;
}

export interface GeminiPrepareResult {
  redacted_prompt: string;
  redactions: RedactionItem[];
  had_redactions: boolean;
  has_screenshot: boolean;
  screenshot_preview_data_url: string | null;
  gemini_model: string;
  gemini_configured: boolean;
  max_output_tokens: number;
}

export interface GeminiSendResult {
  response: string;
  model: string;
  max_output_tokens: number;
  image_sent: boolean;
}

export interface OllamaPullProgress {
  model: string;
  status: string;
  completed: number;
  total: number;
  percent: number | null;
  digest?: string | null;
}

export interface OllamaPullCallbacks {
  onProgress: (progress: OllamaPullProgress) => void;
  onDone: (data: { model: string; status: string }) => void;
  onError: (message: string) => void;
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
