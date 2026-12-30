import type {
  ApplyEditResponse,
  AttachmentMeta,
  ChatMessage,
  ConversationDetail,
  ConversationSummary,
  DisplayInfo,
  EditProposalResponse,
  GeminiPrepareResult,
  GeminiSendResult,
  HealthStatus,
  MemoryDocument,
  MemoryName,
  OllamaPullCallbacks,
  RebuildIndexResult,
  SearchResult,
  StreamCallbacks,
  WatchStatus,
} from "./types";

export function apiUrl(path: string): string {
  if (typeof window !== "undefined" && window.location.protocol === "file:") {
    return `http://127.0.0.1:8000${path}`;
  }
  return path;
}

async function extractError(response: Response, fallback: string): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string };
    if (body.detail) return body.detail;
  } catch {
    // ignore non-JSON errors
  }
  return `${fallback} (HTTP ${response.status}).`;
}

export async function fetchHealth(): Promise<HealthStatus> {
  const response = await fetch(apiUrl("/api/health"));
  if (!response.ok) {
    throw new Error(await extractError(response, "Backend health check failed"));
  }
  return (await response.json()) as HealthStatus;
}

export async function fetchConversations(): Promise<ConversationSummary[]> {
  const response = await fetch(apiUrl("/api/conversations"));
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to load conversations"));
  }
  const data = (await response.json()) as { conversations: ConversationSummary[] };
  return data.conversations;
}

export async function fetchConversation(id: string): Promise<ConversationDetail> {
  const response = await fetch(apiUrl(`/api/conversations/${encodeURIComponent(id)}`));
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to load conversation"));
  }
  return (await response.json()) as ConversationDetail;
}

export async function deleteConversation(id: string): Promise<void> {
  const response = await fetch(apiUrl(`/api/conversations/${encodeURIComponent(id)}`), {
    method: "DELETE",
  });
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to delete conversation"));
  }
}

export async function fetchMemory(name: MemoryName): Promise<MemoryDocument> {
  const response = await fetch(apiUrl(`/api/memory/${encodeURIComponent(name)}`));
  if (!response.ok) {
    throw new Error(await extractError(response, `Failed to load ${name}`));
  }
  return (await response.json()) as MemoryDocument;
}

export async function updateMemory(
  name: MemoryName,
  content: string,
): Promise<MemoryDocument> {
  const response = await fetch(apiUrl(`/api/memory/${encodeURIComponent(name)}`), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
  if (!response.ok) {
    throw new Error(await extractError(response, `Failed to save ${name}`));
  }
  return (await response.json()) as MemoryDocument;
}

export async function searchMemory(
  query: string,
  limit = 6,
): Promise<SearchResult[]> {
  const params = new URLSearchParams({ q: query, limit: String(limit) });
  const response = await fetch(apiUrl(`/api/search?${params.toString()}`));
  if (!response.ok) {
    throw new Error(await extractError(response, "Semantic search failed"));
  }
  const data = (await response.json()) as { results: SearchResult[] };
  return data.results;
}

export async function rebuildIndex(): Promise<RebuildIndexResult> {
  const response = await fetch(apiUrl("/api/index/rebuild"), { method: "POST" });
  if (!response.ok) {
    throw new Error(await extractError(response, "Index rebuild failed"));
  }
  return (await response.json()) as RebuildIndexResult;
}

export async function uploadAttachments(
  files: File[],
): Promise<{ attachments: AttachmentMeta[]; vision_supported: boolean }> {
  const form = new FormData();
  for (const file of files) {
    form.append("files", file);
  }
  const response = await fetch(apiUrl("/api/attachments/upload"), {
    method: "POST",
    body: form,
  });
  if (!response.ok) {
    throw new Error(await extractError(response, "Attachment upload failed"));
  }
  return (await response.json()) as {
    attachments: AttachmentMeta[];
    vision_supported: boolean;
  };
}

export async function proposeAttachmentEdit(
  attachmentId: string,
  proposedContent: string,
  summary?: string,
): Promise<EditProposalResponse> {
  const response = await fetch(
    apiUrl(`/api/attachments/${encodeURIComponent(attachmentId)}/propose-edit`),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        proposed_content: proposedContent,
        summary: summary ?? null,
      }),
    },
  );
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to prepare edit diff"));
  }
  return (await response.json()) as EditProposalResponse;
}

export async function applyAttachmentEdit(
  attachmentId: string,
  params: {
    proposedContent: string;
    approved: boolean;
    summary?: string;
  },
): Promise<ApplyEditResponse> {
  const response = await fetch(
    apiUrl(`/api/attachments/${encodeURIComponent(attachmentId)}/apply-edit`),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        proposed_content: params.proposedContent,
        approved: params.approved,
        summary: params.summary ?? null,
      }),
    },
  );
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to save edited copy"));
  }
  return (await response.json()) as ApplyEditResponse;
}

export async function streamChat(
  params: {
    conversationId: string | null;
    messages: ChatMessage[];
    attachmentIds?: string[];
    signal: AbortSignal;
  },
  callbacks: StreamCallbacks,
): Promise<void> {
  const response = await fetch(apiUrl("/api/chat"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      conversation_id: params.conversationId,
      messages: params.messages.map((m) => ({ role: m.role, content: m.content })),
      attachment_ids: params.attachmentIds ?? [],
    }),
    signal: params.signal,
  });

  if (!response.ok) {
    callbacks.onError(await extractError(response, "Chat request failed"));
    return;
  }

  if (!response.body) {
    callbacks.onError("Backend returned an empty streaming response.");
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processEventBlock = (block: string) => {
    let eventName = "message";
    const dataLines: string[] = [];

    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }

    if (dataLines.length === 0) return;

    const rawData = dataLines.join("\n");
    let payload: Record<string, unknown>;
    try {
      payload = JSON.parse(rawData) as Record<string, unknown>;
    } catch {
      return;
    }

    if (eventName === "meta") {
      callbacks.onMeta({
        conversation_id: String(payload.conversation_id ?? ""),
        model: String(payload.model ?? ""),
      });
    } else if (eventName === "delta") {
      const content = String(payload.content ?? "");
      if (content) callbacks.onDelta(content);
    } else if (eventName === "done") {
      callbacks.onDone({
        conversation_id: String(payload.conversation_id ?? ""),
        title: typeof payload.title === "string" ? payload.title : undefined,
        path: typeof payload.path === "string" ? payload.path : undefined,
        model: typeof payload.model === "string" ? payload.model : undefined,
      });
    } else if (eventName === "error") {
      callbacks.onError(String(payload.message ?? "Unknown streaming error."));
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    buffer = buffer.replace(/\r\n/g, "\n");

    let sepIndex = buffer.indexOf("\n\n");
    while (sepIndex !== -1) {
      const block = buffer.slice(0, sepIndex).trim();
      buffer = buffer.slice(sepIndex + 2);
      if (block) {
        processEventBlock(block);
      }
      sepIndex = buffer.indexOf("\n\n");
    }
  }

  const remaining = buffer.trim();
  if (remaining) {
    processEventBlock(remaining);
  }
}

export async function fetchDisplays(): Promise<DisplayInfo[]> {
  if (typeof window !== "undefined" && window.wingmanDesktop?.getDisplays) {
    try {
      const list = await window.wingmanDesktop.getDisplays();
      if (Array.isArray(list) && list.length > 0) {
        return list;
      }
    } catch {
      // fall through to backend endpoint
    }
  }
  const response = await fetch(apiUrl("/api/watch/displays"));
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to load displays"));
  }
  const data = (await response.json()) as { displays: DisplayInfo[] };
  return data.displays;
}

export async function fetchWatchStatus(): Promise<WatchStatus> {
  const response = await fetch(apiUrl("/api/watch/status"));
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to fetch Watch Mode status"));
  }
  return (await response.json()) as WatchStatus;
}

export async function startWatch(
  region?: string,
  displayIndex?: number | null,
): Promise<WatchStatus> {
  const response = await fetch(apiUrl("/api/watch/start"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      region: region?.trim() || null,
      display_index: displayIndex ?? null,
    }),
  });
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to start Watch Mode"));
  }
  return (await response.json()) as WatchStatus;
}

export async function stopWatch(): Promise<WatchStatus> {
  const response = await fetch(apiUrl("/api/watch/stop"), { method: "POST" });
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to stop Watch Mode"));
  }
  return (await response.json()) as WatchStatus;
}

export async function resumeWatch(): Promise<WatchStatus> {
  const response = await fetch(apiUrl("/api/watch/resume"), { method: "POST" });
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to resume Watch Mode"));
  }
  return (await response.json()) as WatchStatus;
}

export async function prepareGeminiEscalation(
  prompt: string,
  includeLatestScreenshot: boolean,
): Promise<GeminiPrepareResult> {
  const response = await fetch(apiUrl("/api/gemini/prepare"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prompt,
      include_latest_screenshot: includeLatestScreenshot,
    }),
  });
  if (!response.ok) {
    throw new Error(await extractError(response, "Failed to prepare Gemini prompt"));
  }
  return (await response.json()) as GeminiPrepareResult;
}

export async function sendGeminiEscalation(params: {
  prompt: string;
  approved: boolean;
  attachImage: boolean;
  imageExplicitlyApproved: boolean;
}): Promise<GeminiSendResult> {
  const response = await fetch(apiUrl("/api/gemini/send"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      prompt: params.prompt,
      approved: params.approved,
      attach_image: params.attachImage,
      image_explicitly_approved: params.imageExplicitlyApproved,
    }),
  });
  if (!response.ok) {
    throw new Error(await extractError(response, "Gemini request failed"));
  }
  return (await response.json()) as GeminiSendResult;
}

export async function pullOllamaModel(
  params: { model?: string; signal?: AbortSignal },
  callbacks: OllamaPullCallbacks,
): Promise<void> {
  const response = await fetch(apiUrl("/api/ollama/pull"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model: params.model ?? null }),
    signal: params.signal,
  });

  if (!response.ok) {
    callbacks.onError(await extractError(response, "Failed to start model download"));
    return;
  }

  if (!response.body) {
    callbacks.onError("Backend returned an empty streaming response.");
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processEventBlock = (block: string) => {
    let eventName = "message";
    const dataLines: string[] = [];

    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }

    if (dataLines.length === 0) return;

    let payload: Record<string, unknown>;
    try {
      payload = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
    } catch {
      return;
    }

    if (eventName === "progress") {
      callbacks.onProgress({
        model: String(payload.model ?? ""),
        status: String(payload.status ?? "downloading"),
        completed: Number(payload.completed ?? 0),
        total: Number(payload.total ?? 0),
        percent: typeof payload.percent === "number" ? payload.percent : null,
        digest: typeof payload.digest === "string" ? payload.digest : null,
      });
    } else if (eventName === "done") {
      callbacks.onDone({
        model: String(payload.model ?? ""),
        status: String(payload.status ?? "success"),
      });
    } else if (eventName === "error") {
      callbacks.onError(String(payload.message ?? "Model download failed."));
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    buffer = buffer.replace(/\r\n/g, "\n");

    let sepIndex = buffer.indexOf("\n\n");
    while (sepIndex !== -1) {
      const block = buffer.slice(0, sepIndex).trim();
      buffer = buffer.slice(sepIndex + 2);
      if (block) {
        processEventBlock(block);
      }
      sepIndex = buffer.indexOf("\n\n");
    }
  }

  const remaining = buffer.trim();
  if (remaining) {
    processEventBlock(remaining);
  }
}
