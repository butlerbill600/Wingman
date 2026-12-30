import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Download, RefreshCw, X } from "lucide-react";
import {
  apiUrl,
  applyAttachmentEdit,
  deleteConversation,
  fetchConversation,
  fetchConversations,
  fetchDisplays,
  fetchHealth,
  fetchWatchStatus,
  proposeAttachmentEdit,
  pullOllamaModel,
  resumeWatch,
  startWatch,
  stopWatch,
  streamChat,
  uploadAttachments,
} from "./api";
import { ApprovalModal } from "./components/ApprovalModal";
import { AttachmentEditModal } from "./components/AttachmentEditModal";
import { ChatWindow } from "./components/ChatWindow";
import { MemoryEditorModal } from "./components/MemoryEditorModal";
import { MemorySidebar } from "./components/MemorySidebar";
import { WatchModeBar } from "./components/WatchModeBar";
import type {
  AttachmentMeta,
  ChatMessage,
  ConversationSummary,
  DisplayInfo,
  EditProposalInput,
  EditProposalResponse,
  GeminiSendResult,
  HealthStatus,
  MemoryName,
  OllamaPullProgress,
  PendingAttachment,
  WatchStatus,
} from "./types";

const DISPLAY_STORAGE_KEY = "wingman.watch.displayIndex";
const DEFAULT_DISPLAYS: DisplayInfo[] = [
  {
    index: 1,
    id: "1",
    name: "Display 1 (Primary)",
    width: 0,
    height: 0,
    primary: true,
  },
];

function readSavedDisplayIndex(): number {
  try {
    const raw = window.localStorage.getItem(DISPLAY_STORAGE_KEY);
    const parsed = raw ? Number.parseInt(raw, 10) : 1;
    return Number.isFinite(parsed) && parsed >= 1 ? parsed : 1;
  } catch {
    return 1;
  }
}

const INITIAL_WATCH_STATUS: WatchStatus = {
  state: "stopped",
  region: null,
  interval_seconds: 15,
  idle_timeout_seconds: 300,
  last_capture_at: null,
  last_hash: null,
  unchanged_seconds: 0,
  idle_prompted: false,
  latest_observation: null,
  has_frame: false,
  error: null,
};

export function App() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editingMemory, setEditingMemory] = useState<MemoryName | null>(null);
  const [watchStatus, setWatchStatus] = useState<WatchStatus>(INITIAL_WATCH_STATUS);
  const [displays, setDisplays] = useState<DisplayInfo[]>(DEFAULT_DISPLAYS);
  const [selectedDisplayIndex, setSelectedDisplayIndex] = useState<number>(() =>
    readSavedDisplayIndex(),
  );
  const [watchBusy, setWatchBusy] = useState(false);
  const [watchError, setWatchError] = useState<string | null>(null);
  const [approvalOpen, setApprovalOpen] = useState(false);
  const [ollamaDesktopNotice, setOllamaDesktopNotice] = useState<string | null>(null);
  const [pendingAttachments, setPendingAttachments] = useState<PendingAttachment[]>([]);
  const [visionWarning, setVisionWarning] = useState<string | null>(null);
  const [reviewingProposal, setReviewingProposal] = useState<EditProposalResponse | null>(null);
  const [editSaving, setEditSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [pullingModel, setPullingModel] = useState(false);
  const [pullProgress, setPullProgress] = useState<OllamaPullProgress | null>(null);
  const [pullError, setPullError] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const pullAbortRef = useRef<AbortController | null>(null);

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

  const applyDisplayList = useCallback((list: DisplayInfo[]) => {
    const nextList = list.length > 0 ? list : DEFAULT_DISPLAYS;
    setDisplays(nextList);
    setSelectedDisplayIndex((current) => {
      const stillPresent = nextList.some((d) => d.index === current);
      if (stillPresent) return current;
      const primary = nextList.find((d) => d.primary) ?? nextList[0];
      const fallbackIndex = primary ? primary.index : 1;
      try {
        window.localStorage.setItem(DISPLAY_STORAGE_KEY, String(fallbackIndex));
      } catch {
        // ignore storage errors
      }
      return fallbackIndex;
    });
  }, []);

  useEffect(() => {
    void refreshHealth();
    void refreshConversations();
    void fetchWatchStatus()
      .then(setWatchStatus)
      .catch(() => {});
    void fetchDisplays()
      .then(applyDisplayList)
      .catch(() => {});
  }, [refreshHealth, refreshConversations, applyDisplayList]);

  useEffect(() => {
    const bridge = window.wingmanDesktop;
    if (!bridge) return;
    void bridge.checkOllama().then((res) => {
      setOllamaDesktopNotice(res.running ? null : res.message);
    });
    const unsubOllama = bridge.onOllamaStatus((res) => {
      setOllamaDesktopNotice(res.running ? null : res.message);
    });
    const unsubDisplays = bridge.onDisplaysChanged
      ? bridge.onDisplaysChanged(applyDisplayList)
      : () => {};
    return () => {
      unsubOllama();
      unsubDisplays();
    };
  }, [applyDisplayList]);

  useEffect(() => {
    const source = new EventSource(apiUrl("/api/watch/events"));

    const onStatus = (event: MessageEvent<string>) => {
      try {
        const next = JSON.parse(event.data) as WatchStatus;
        setWatchStatus(next);
      } catch {
        // ignore malformed event
      }
    };

    const onObservation = (event: MessageEvent<string>) => {
      try {
        const payload = JSON.parse(event.data) as { status?: WatchStatus };
        if (payload.status) setWatchStatus(payload.status);
      } catch {
        // ignore
      }
    };

    const onIdleCheckin = (event: MessageEvent<string>) => {
      try {
        const payload = JSON.parse(event.data) as {
          message?: string;
          status?: WatchStatus;
        };
        if (payload.status) setWatchStatus(payload.status);
        setMessages((prev) => [
          ...prev,
          {
            role: "assistant",
            content:
              `${payload.message ?? "Are you still there?"} Watch Mode has been paused after 5 minutes without screen changes. Click **Resume** in the Watch Mode bar to continue.`,
          },
        ]);
      } catch {
        // ignore
      }
    };

    const onWatchError = (event: MessageEvent<string>) => {
      try {
        const payload = JSON.parse(event.data) as {
          message?: string;
          status?: WatchStatus;
        };
        if (payload.status) setWatchStatus(payload.status);
        if (payload.message) setWatchError(payload.message);
      } catch {
        // ignore
      }
    };

    source.addEventListener("status", onStatus as EventListener);
    source.addEventListener("observation", onObservation as EventListener);
    source.addEventListener("idle_checkin", onIdleCheckin as EventListener);
    source.addEventListener("error", onWatchError as EventListener);

    return () => {
      source.close();
    };
  }, []);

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

  const handleSelectDisplay = (displayIndex: number) => {
    setSelectedDisplayIndex(displayIndex);
    try {
      window.localStorage.setItem(DISPLAY_STORAGE_KEY, String(displayIndex));
    } catch {
      // ignore storage errors
    }
  };

  const handleWatchStart = async (region: string, displayIndex: number) => {
    setWatchBusy(true);
    setWatchError(null);
    try {
      const next = await startWatch(region, displayIndex);
      setWatchStatus(next);
    } catch (err) {
      setWatchError(err instanceof Error ? err.message : "Failed to start Watch Mode.");
    } finally {
      setWatchBusy(false);
    }
  };

  const handleWatchStop = async () => {
    setWatchBusy(true);
    setWatchError(null);
    try {
      const next = await stopWatch();
      setWatchStatus(next);
    } catch (err) {
      setWatchError(err instanceof Error ? err.message : "Failed to stop Watch Mode.");
    } finally {
      setWatchBusy(false);
    }
  };

  const handleWatchResume = async () => {
    setWatchBusy(true);
    setWatchError(null);
    try {
      const next = await resumeWatch();
      setWatchStatus(next);
    } catch (err) {
      setWatchError(err instanceof Error ? err.message : "Failed to resume Watch Mode.");
    } finally {
      setWatchBusy(false);
    }
  };

  const handleGeminiComplete = (sentPrompt: string, result: GeminiSendResult) => {
    setMessages((prev) => [
      ...prev,
      { role: "user", content: sentPrompt },
      {
        role: "assistant",
        content: `**[Gemini · ${result.model}${result.image_sent ? " · with screenshot" : ""}]**\n\n${result.response}`,
      },
    ]);
  };

  const handleDownloadModel = async () => {
    if (!health?.model || pullingModel) return;
    setPullingModel(true);
    setPullError(null);
    setPullProgress({
      model: health.model,
      status: "Starting download…",
      completed: 0,
      total: 0,
      percent: null,
    });

    const controller = new AbortController();
    pullAbortRef.current = controller;
    let errored = false;

    try {
      await pullOllamaModel(
        { model: health.model, signal: controller.signal },
        {
          onProgress: (progress) => {
            setPullProgress(progress);
          },
          onDone: () => {
            setPullProgress(null);
            setPullError(null);
          },
          onError: (message) => {
            errored = true;
            setPullError(message);
          },
        },
      );
      if (!errored) {
        await refreshHealth();
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setPullProgress(null);
      } else {
        setPullError(err instanceof Error ? err.message : "Model download failed.");
      }
    } finally {
      pullAbortRef.current = null;
      setPullingModel(false);
    }
  };

  const handleCancelDownload = () => {
    pullAbortRef.current?.abort();
    pullAbortRef.current = null;
    setPullingModel(false);
    setPullProgress(null);
  };

  const lastUserMessage =
    [...messages].reverse().find((m) => m.role === "user")?.content ?? "";

  const handleAttachFiles = async (files: File[]) => {
    setError(null);
    const items: PendingAttachment[] = files.map((file) => ({
      localId: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      file,
      previewUrl: file.type.startsWith("image/") ? URL.createObjectURL(file) : undefined,
      status: "uploading",
    }));
    setPendingAttachments((prev) => [...prev, ...items]);

    try {
      const result = await uploadAttachments(files);
      if (!result.vision_supported) {
        setVisionWarning(
          `Active model (${health?.model ?? "current model"}) is not vision-capable; image metadata was stored, but pixels won't be sent.`,
        );
      }
      setPendingAttachments((prev) =>
        prev.map((entry) => {
          const idx = items.findIndex((it) => it.localId === entry.localId);
          if (idx === -1) return entry;
          const uploadedMeta = result.attachments[idx];
          if (!uploadedMeta) {
            return { ...entry, status: "error", error: "Upload response missing." };
          }
          return {
            ...entry,
            status: "ready",
            meta: { ...uploadedMeta, previewUrl: entry.previewUrl },
          };
        }),
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Attachment upload failed.";
      setPendingAttachments((prev) =>
        prev.map((entry) =>
          items.some((it) => it.localId === entry.localId)
            ? { ...entry, status: "error", error: msg }
            : entry,
        ),
      );
    }
  };

  const handleRemoveAttachment = (localId: string) => {
    setPendingAttachments((prev) => {
      const target = prev.find((item) => item.localId === localId);
      if (target?.previewUrl) {
        URL.revokeObjectURL(target.previewUrl);
      }
      return prev.filter((item) => item.localId !== localId);
    });
  };

  const handleReviewEditProposal = async (proposal: EditProposalInput) => {
    setEditError(null);
    try {
      const prepared = await proposeAttachmentEdit(
        proposal.attachment_id,
        proposal.proposed_content,
        proposal.summary,
      );
      setReviewingProposal(prepared);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not prepare copy edit diff.",
      );
    }
  };

  const handleApproveEditCopy = async () => {
    if (!reviewingProposal) return;
    setEditSaving(true);
    setEditError(null);
    try {
      const saved = await applyAttachmentEdit(reviewingProposal.attachment_id, {
        proposedContent: reviewingProposal.proposed_content,
        approved: true,
        summary: reviewingProposal.summary,
      });
      setReviewingProposal(null);
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content:
            `Saved edited copy **\`${saved.copy_filename}\`** (original \`${saved.original_filename}\` was left untouched).\n\n` +
            `- **Copy path:** \`${saved.copy_path}\`\n` +
            `- **Original path:** \`${saved.original_path}\`\n` +
            `- **Recorded in memory:** Both versions are indexed in \`memory.md\` for future reference.`,
        },
      ]);
    } catch (err) {
      setEditError(err instanceof Error ? err.message : "Failed to save edited copy.");
    } finally {
      setEditSaving(false);
    }
  };

  const handleSend = async (text: string) => {
    setError(null);
    const readyMetas: AttachmentMeta[] = pendingAttachments
      .filter((item) => item.status === "ready" && item.meta)
      .map((item) => item.meta as AttachmentMeta);
    const attachmentIds = readyMetas.map((m) => m.id);

    const userMessage: ChatMessage = {
      role: "user",
      content: text,
      attachments: readyMetas.length > 0 ? readyMetas : undefined,
    };
    const nextHistory = [...messages, userMessage];
    setMessages([...nextHistory, { role: "assistant", content: "" }]);
    setPendingAttachments((prev) => prev.filter((item) => item.status !== "ready"));
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    let streamErrored = false;

    try {
      await streamChat(
        {
          conversationId: activeConversationId,
          messages: nextHistory,
          attachmentIds,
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

  const isElectron = Boolean(window.wingmanDesktop?.isElectron);

  const modelMissing = Boolean(
    !healthLoading && health && health.ollama_reachable && !health.model_available,
  );
  const showOfflineBanner = Boolean(
    (!healthLoading && health && !health.ollama_reachable && health.error) ||
      (!healthLoading && !health && ollamaDesktopNotice),
  );

  return (
    <div className={`app-shell ${isElectron ? "app-shell--electron" : ""}`}>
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
        <WatchModeBar
          status={watchStatus}
          displays={displays}
          selectedDisplayIndex={selectedDisplayIndex}
          busy={watchBusy}
          error={watchError}
          onSelectDisplay={handleSelectDisplay}
          onStart={(region, displayIndex) =>
            void handleWatchStart(region, displayIndex)
          }
          onStop={() => void handleWatchStop()}
          onResume={() => void handleWatchResume()}
          onAskGemini={() => setApprovalOpen(true)}
        />

        {showOfflineBanner && (
          <div className="health-banner" role="alert">
            <AlertTriangle size={16} className="health-banner-icon" />
            <span className="health-banner-text">
              {health?.error || ollamaDesktopNotice}
            </span>
            <button
              type="button"
              className="btn-retry"
              onClick={() => {
                void refreshHealth();
                if (window.wingmanDesktop) {
                  void window.wingmanDesktop.checkOllama().then((res) => {
                    setOllamaDesktopNotice(res.running ? null : res.message);
                  });
                }
              }}
            >
              <RefreshCw size={13} />
              <span>Retry</span>
            </button>
          </div>
        )}

        {modelMissing && health && (
          <div className="model-setup-banner" role="status">
            <div className="model-setup-top">
              <div className="model-setup-info">
                <div className="model-setup-title">
                  Model <code>{health.model}</code> is not installed locally
                </div>
                <div className="model-setup-subtitle">
                  {pullError ? (
                    <span className="model-setup-error">{pullError}</span>
                  ) : pullingModel && pullProgress ? (
                    <span>
                      {pullProgress.percent !== null
                        ? `Downloading ${health.model}… ${Math.round(pullProgress.percent)}%`
                        : `${pullProgress.status}…`}
                    </span>
                  ) : (
                    <span>
                      Download it from Ollama to start chatting privately on your Mac.
                    </span>
                  )}
                </div>
              </div>

              <div className="model-setup-actions">
                {pullingModel ? (
                  <button
                    type="button"
                    className="btn-secondary"
                    onClick={handleCancelDownload}
                  >
                    <X size={13} />
                    <span>Cancel</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    className="btn-primary"
                    onClick={() => void handleDownloadModel()}
                  >
                    {pullError ? <RefreshCw size={13} /> : <Download size={13} />}
                    <span>{pullError ? "Retry" : "Download Model"}</span>
                  </button>
                )}
              </div>
            </div>

            {pullingModel && (
              <div className="model-progress-track" aria-label="Model download progress">
                <div
                  className={`model-progress-fill ${
                    pullProgress?.percent === null || pullProgress?.percent === undefined
                      ? "model-progress-fill--indeterminate"
                      : ""
                  }`}
                  style={
                    pullProgress?.percent !== null && pullProgress?.percent !== undefined
                      ? { width: `${Math.min(100, Math.max(0, pullProgress.percent))}%` }
                      : undefined
                  }
                />
              </div>
            )}
          </div>
        )}

        <ChatWindow
          messages={messages}
          streaming={streaming}
          error={error}
          activeModel={health?.model ?? "gemma4:12b-mlx"}
          pendingAttachments={pendingAttachments}
          visionWarning={visionWarning}
          onAttachFiles={(files) => void handleAttachFiles(files)}
          onRemoveAttachment={handleRemoveAttachment}
          onDismissVisionWarning={() => setVisionWarning(null)}
          onReviewEditProposal={(prop) => void handleReviewEditProposal(prop)}
          onSend={(text) => void handleSend(text)}
          onStop={handleStop}
        />
      </main>

      <MemoryEditorModal
        memoryName={editingMemory}
        onClose={() => setEditingMemory(null)}
      />

      <ApprovalModal
        open={approvalOpen}
        initialPrompt={lastUserMessage}
        hasWatchFrame={watchStatus.has_frame}
        onClose={() => setApprovalOpen(false)}
        onComplete={handleGeminiComplete}
      />

      <AttachmentEditModal
        proposal={reviewingProposal}
        saving={editSaving}
        error={editError}
        onApprove={() => void handleApproveEditCopy()}
        onCancel={() => {
          if (!editSaving) {
            setReviewingProposal(null);
            setEditError(null);
          }
        }}
      />
    </div>
  );
}
