import { useState } from "react";
import { FileText, MessageSquarePlus, Sparkles, Trash2 } from "lucide-react";
import type { ConversationSummary, HealthStatus } from "../types";

interface MemorySidebarProps {
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  health: HealthStatus | null;
  healthLoading: boolean;
  onNewChat: () => void;
  onSelectConversation: (id: string) => void;
  onDeleteConversation: (id: string) => void;
}

function formatUpdatedAt(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
}

export function MemorySidebar({
  conversations,
  activeConversationId,
  health,
  healthLoading,
  onNewChat,
  onSelectConversation,
  onDeleteConversation,
}: MemorySidebarProps) {
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const statusDotClass = healthLoading
    ? "status-dot status-dot--loading"
    : health?.ok
      ? "status-dot status-dot--ok"
      : "status-dot status-dot--error";

  const statusLabel = healthLoading
    ? "Checking Ollama…"
    : health?.ok
      ? "Ollama ready"
      : health?.ollama_reachable
        ? "Model missing"
        : "Ollama offline";

  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <div className="brand">
          <span className="brand-mark">W</span>
          <div>
            <div className="brand-title">Wingman</div>
            <div className="brand-subtitle">Local-first assistant</div>
          </div>
        </div>
        <button className="btn-new-chat" onClick={onNewChat} type="button">
          <MessageSquarePlus size={15} />
          <span>New chat</span>
        </button>
      </div>

      <div className="sidebar-section sidebar-section--grow">
        <div className="sidebar-section-label">Conversations</div>
        <div className="conversation-list">
          {conversations.length === 0 ? (
            <div className="sidebar-empty">
              Saved transcripts in <code>data/conversations/</code> appear here.
            </div>
          ) : (
            conversations.map((conv) => {
              const isActive = conv.id === activeConversationId;
              return (
                <div
                  key={conv.id}
                  className={`conversation-item ${isActive ? "conversation-item--active" : ""}`}
                >
                  <button
                    type="button"
                    className="conversation-select"
                    onClick={() => onSelectConversation(conv.id)}
                    title={conv.title}
                  >
                    <span className="conversation-title">{conv.title}</span>
                    <span className="conversation-meta">
                      {formatUpdatedAt(conv.updated_at)}
                    </span>
                  </button>
                  <button
                    type="button"
                    className="conversation-delete"
                    aria-label={`Delete ${conv.title}`}
                    disabled={deletingId === conv.id}
                    onClick={async () => {
                      setDeletingId(conv.id);
                      try {
                        await onDeleteConversation(conv.id);
                      } finally {
                        setDeletingId(null);
                      }
                    }}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              );
            })
          )}
        </div>
      </div>

      <div className="sidebar-section sidebar-memory">
        <div className="sidebar-section-label">
          <span>Memory</span>
          <span className="badge-soon">Milestone 2</span>
        </div>
        <div className="memory-placeholder-item">
          <FileText size={14} />
          <span>memory.md</span>
        </div>
        <div className="memory-placeholder-item">
          <Sparkles size={14} />
          <span>style_profile.md</span>
        </div>
      </div>

      <div className="sidebar-footer">
        <div className="status-row">
          <span className={statusDotClass} />
          <span className="status-text">{statusLabel}</span>
        </div>
        <div className="model-tag" title={health?.model ?? ""}>
          {health?.model ?? "Loading model…"}
        </div>
      </div>
    </aside>
  );
}
