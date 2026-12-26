import type {
  ChatMessage,
  ConversationDetail,
  ConversationSummary,
  HealthStatus,
  StreamCallbacks,
} from "./types";

export async function fetchHealth(): Promise<HealthStatus> {
  const response = await fetch("/api/health");
  if (!response.ok) {
    throw new Error(`Backend health check failed (HTTP ${response.status}).`);
  }
  return (await response.json()) as HealthStatus;
}

export async function fetchConversations(): Promise<ConversationSummary[]> {
  const response = await fetch("/api/conversations");
  if (!response.ok) {
    throw new Error(`Failed to load conversations (HTTP ${response.status}).`);
  }
  const data = (await response.json()) as { conversations: ConversationSummary[] };
  return data.conversations;
}

export async function fetchConversation(id: string): Promise<ConversationDetail> {
  const response = await fetch(`/api/conversations/${encodeURIComponent(id)}`);
  if (!response.ok) {
    throw new Error(`Failed to load conversation (HTTP ${response.status}).`);
  }
  return (await response.json()) as ConversationDetail;
}

export async function deleteConversation(id: string): Promise<void> {
  const response = await fetch(`/api/conversations/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
  if (!response.ok) {
    throw new Error(`Failed to delete conversation (HTTP ${response.status}).`);
  }
}

export async function streamChat(
  params: {
    conversationId: string | null;
    messages: ChatMessage[];
    signal: AbortSignal;
  },
  callbacks: StreamCallbacks,
): Promise<void> {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      conversation_id: params.conversationId,
      messages: params.messages,
    }),
    signal: params.signal,
  });

  if (!response.ok) {
    let message = `Chat request failed (HTTP ${response.status}).`;
    try {
      const errBody = (await response.json()) as { detail?: string };
      if (errBody.detail) {
        message = errBody.detail;
      }
    } catch {
      // keep default HTTP message
    }
    callbacks.onError(message);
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
