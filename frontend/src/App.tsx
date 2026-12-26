import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, RefreshCw } from "lucide-react";
import {
  deleteConversation,
  fetchConversation,
  fetchConversations,
  fetchHealth,
  streamChat,
} from "./api";
import { ChatWindow } from "./components/ChatWindow";
import { MemoryEditorModal } from "./components/MemoryEditorModal";
import { MemorySidebar } from "./components/MemorySidebar";
import type {
  ChatMessage,
  ConversationSummary,
  HealthStatus,
  MemoryName,
} from "./types";

export function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editingMemory, setEditingMemory] = useState<MemoryName | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  const refreshHealth = useCallback(async () => {
    setHealthLoading(true);
    try {
      const status = await fetchHealth();
      setHealth(status);
    } catch (err) {
      setHealth({
        ok: false,
        ollama_reachable: false,
        model: "unknown",
        model_available: false,
        installed_models: [],
        ollama_base_url: "http://localhost:11434",
        error:
          err instanceof Error
            ? `${err.message} Make sure the FastAPI backend is running on 127.0.0.1:8000.`
            : "Backend is unreachable on 127.0.0.1:8000.",
      });
    } finally {
      setHealthLoading(false);
    }
  }, []);

  const refreshConversations = useCallback(async () => {
    try {
      const list = await fetchConversations();
      setConversations(list);
    } catch {
      // Backend error is surfaced through the health banner
    }
  }, []);

  useEffect(() => {
    void refreshHealth();
    void refreshConversations();
  }, [refreshHealth, refreshConversations]);

  const handleNewChat = () => {
    abortRef.current?.abort();
    setStreaming(false);
    setActiveConversationId(null);
    setMessages([]);
    setError(null);
  };

  const handleSelectConversation = async (id: string) => {
    abortRef.current?.abort();
    setStreaming(false);
    setError(null);
    try {
      const detail = await fetchConversation(id);
      setActiveConversationId(detail.id);
      setMessages(detail.messages);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load conversation.");
    }
  };

  const handleDeleteConversation = async (id: string) => {
    try {
      await deleteConversation(id);
      if (id === activeConversationId) {
        setActiveConversationId(null);
        setMessages([]);
      }
      await refreshConversations();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete conversation.");
    }
  };

  const handleStop = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
  };

  const handleSend = async (text: string) => {
    setError(null);
    const userMessage: ChatMessage = { role: "user", content: text };
    const nextHistory = [...messages, userMessage];
    setMessages([...nextHistory, { role: "assistant", content: "" }]);
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    let streamErrored = false;

    try {
      await streamChat(
        {
          conversationId: activeConversationId,
          messages: nextHistory,
          signal: controller.signal,
        },
        {
          onMeta: (meta) => {
            if (meta.conversation_id) {
              setActiveConversationId(meta.conversation_id);
            }
          },
          onDelta: (chunk) => {
            setMessages((prev) => {
              if (prev.length === 0) return prev;
              const updated = [...prev];
              const last = updated[updated.length - 1];
              if (last.role === "assistant") {
                updated[updated.length - 1] = {
                  ...last,
                  content: last.content + chunk,
                };
              }
              return updated;
            });
          },
          onDone: (done) => {
            if (done.conversation_id) {
              setActiveConversationId(done.conversation_id);
            }
          },
          onError: (msg) => {
            streamErrored = true;
            setError(msg);
          },
        },
      );

      if (streamErrored) {
        setMessages((prev) => {
          if (
            prev.length > 0 &&
            prev[prev.length - 1].role === "assistant" &&
            !prev[prev.length - 1].content
          ) {
            return prev.slice(0, -1);
          }
          return prev;
        });
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        // User stopped streaming; keep any partial assistant output already rendered.
      } else {
        setError(err instanceof Error ? err.message : "Streaming connection failed.");
        setMessages((prev) => {
          if (
            prev.length > 0 &&
            prev[prev.length - 1].role === "assistant" &&
            !prev[prev.length - 1].content
          ) {
            return prev.slice(0, -1);
          }
          return prev;
        });
      }
    } finally {
      abortRef.current = null;
      setStreaming(false);
      await refreshConversations();
    }
  };

  return (
    <div className="app-shell">
      <MemorySidebar
        conversations={conversations}
        activeConversationId={activeConversationId}
        health={health}
        healthLoading={healthLoading}
        onNewChat={handleNewChat}
        onSelectConversation={(id) => void handleSelectConversation(id)}
        onDeleteConversation={(id) => void handleDeleteConversation(id)}
        onOpenMemory={(name) => setEditingMemory(name)}
      />

      <main className="main-pane">
        {!healthLoading && health && !health.ok && health.error && (
          <div className="health-banner" role="alert">
            <AlertTriangle size={16} className="health-banner-icon" />
            <span className="health-banner-text">{health.error}</span>
            <button
              type="button"
              className="btn-retry"
              onClick={() => void refreshHealth()}
            >
              <RefreshCw size={13} />
              <span>Retry</span>
            </button>
          </div>
        )}

        <ChatWindow
          messages={messages}
          streaming={streaming}
          error={error}
          activeModel={health?.model ?? "gemma4:12b-mlx"}
          onSend={(text) => void handleSend(text)}
          onStop={handleStop}
        />
      </main>

      <MemoryEditorModal
        memoryName={editingMemory}
        onClose={() => setEditingMemory(null)}
      />
    </div>
  );
}
