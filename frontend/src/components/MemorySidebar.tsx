import { useState, type FormEvent } from "react";
import {
  FileText,
  MessageSquarePlus,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { rebuildIndex, searchMemory } from "../api";
import type {
  ConversationSummary,
  HealthStatus,
  MemoryName,
  SearchResult,
} from "../types";

interface MemorySidebarProps {
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  health: HealthStatus | null;
  healthLoading: boolean;
  onNewChat: () => void;
  onSelectConversation: (id: string) => void;
  onDeleteConversation: (id: string) => void;
  onOpenMemory: (name: MemoryName) => void;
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
  onOpenMemory,
}: MemorySidebarProps) {
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [searchResults, setSearchResults] = useState<SearchResult[] | null>(null);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [rebuilding, setRebuilding] = useState(false);
  const [indexNotice, setIndexNotice] = useState<string | null>(null);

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

  const handleSearch = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = searchQuery.trim();
    if (!trimmed) {
      setSearchResults(null);
      setSearchError(null);
      return;
    }
    setSearching(true);
    setSearchError(null);
    try {
      const results = await searchMemory(trimmed, 6);
      setSearchResults(results);
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : "Search failed.");
      setSearchResults(null);
    } finally {
      setSearching(false);
    }
  };

  const clearSearch = () => {
    setSearchQuery("");
    setSearchResults(null);
    setSearchError(null);
  };

  const handleRebuildIndex = async () => {
    setRebuilding(true);
    setSearchError(null);
    setIndexNotice(null);
    try {
      const summary = await rebuildIndex();
      setIndexNotice(
        `Indexed ${summary.indexed_files} file(s), ${summary.total_chunks} chunk(s).`,
      );
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : "Index rebuild failed.");
    } finally {
      setRebuilding(false);
    }
  };

  const handleSelectSearchHit = (hit: SearchResult) => {
    if (hit.path === "memory.md") {
      onOpenMemory("memory");
      return;
    }
    if (hit.path === "style_profile.md") {
      onOpenMemory("style_profile");
      return;
    }
    const convMatch = /^conversations\/([a-zA-Z0-9_-]+)\.md$/.exec(hit.path);
    if (convMatch) {
      onSelectConversation(convMatch[1]);
    }
  };

  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <div className="brand">
          <img
            src="./icon.png"
            alt="Wingman"
            className="brand-mark-img"
          />
          <div>
            <div className="brand-title">Wingman</div>
            <div className="brand-subtitle">Local-first assistant</div>
          </div>
        </div>
        <button className="btn-new-chat" onClick={onNewChat} type="button">
          <MessageSquarePlus size={15} />
          <span>New chat</span>
        </button>

        <form className="search-form" onSubmit={(e) => void handleSearch(e)}>
          <Search size={14} className="search-icon" />
          <input
            type="text"
            className="search-input"
            placeholder="Semantic search…"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
          />
          {searchQuery && (
            <button
              type="button"
              className="search-clear"
              onClick={clearSearch}
              aria-label="Clear search"
            >
              <X size={13} />
            </button>
          )}
        </form>
      </div>

      {searchError && (
        <div className="sidebar-notice sidebar-notice--error">{searchError}</div>
      )}
      {indexNotice && (
        <div className="sidebar-notice sidebar-notice--ok">{indexNotice}</div>
      )}

      {searchResults !== null ? (
        <div className="sidebar-section sidebar-section--grow">
          <div className="sidebar-section-label">
            <span>{searching ? "Searching…" : `Matches (${searchResults.length})`}</span>
            <button type="button" className="link-btn" onClick={clearSearch}>
              Back
            </button>
          </div>
          <div className="conversation-list">
            {searchResults.length === 0 ? (
              <div className="sidebar-empty">
                No indexed matches. Try rebuilding the index below.
              </div>
            ) : (
              searchResults.map((hit, idx) => (
                <button
                  key={`${hit.path}-${hit.chunk_index}-${idx}`}
                  type="button"
                  className="search-hit"
                  onClick={() => handleSelectSearchHit(hit)}
                >
                  <div className="search-hit-header">
                    <span className="search-hit-path">{hit.path}</span>
                    <span className="search-hit-score">
                      {Math.round(hit.score * 100)}%
                    </span>
                  </div>
                  <div className="search-hit-snippet">{hit.content}</div>
                </button>
              ))
            )}
          </div>
        </div>
      ) : (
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
      )}

      <div className="sidebar-section sidebar-memory">
        <div className="sidebar-section-label">
          <span>Memory & Index</span>
          <button
            type="button"
            className="icon-action-btn"
            onClick={() => void handleRebuildIndex()}
            disabled={rebuilding}
            title="Rebuild sqlite-vec search index from data/"
          >
            <RefreshCw size={12} className={rebuilding ? "spin" : ""} />
            <span>{rebuilding ? "Indexing" : "Rebuild"}</span>
          </button>
        </div>
        <button
          type="button"
          className="memory-item-btn"
          onClick={() => onOpenMemory("memory")}
        >
          <FileText size={14} />
          <span>memory.md</span>
        </button>
        <button
          type="button"
          className="memory-item-btn"
          onClick={() => onOpenMemory("style_profile")}
        >
          <Sparkles size={14} />
          <span>style_profile.md</span>
        </button>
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
