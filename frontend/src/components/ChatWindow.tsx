import {
  Children,
  isValidElement,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";
import {
  Check,
  Copy,
  FileCode,
  FileDiff,
  FileText,
  Film,
  Image as ImageIcon,
  Paperclip,
  Plus,
  Send,
  Square,
  X,
} from "lucide-react";
import type {
  AttachmentKind,
  ChatMessage,
  EditProposalInput,
  PendingAttachment,
} from "../types";

interface ChatWindowProps {
  messages: ChatMessage[];
  streaming: boolean;
  error: string | null;
  activeModel: string;
  pendingAttachments: PendingAttachment[];
  visionWarning: string | null;
  onAttachFiles: (files: File[]) => void;
  onRemoveAttachment: (localId: string) => void;
  onDismissVisionWarning: () => void;
  onReviewEditProposal: (proposal: EditProposalInput) => void;
  onSend: (text: string) => void;
  onStop: () => void;
}

function extractText(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") {
    return String(node);
  }
  if (Array.isArray(node)) {
    return node.map(extractText).join("");
  }
  if (isValidElement<{ children?: ReactNode }>(node)) {
    return extractText(node.props.children);
  }
  return "";
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const [copied, setCopied] = useState(false);

  const codeChild = Children.toArray(children).find((child) =>
    isValidElement<{ className?: string; children?: ReactNode }>(child),
  );
  const className =
    isValidElement<{ className?: string }>(codeChild) && codeChild.props.className
      ? codeChild.props.className
      : "";
  const langMatch = /language-([a-zA-Z0-9_-]+)/.exec(className);
  const language = langMatch ? langMatch[1] : "code";
  const rawCode = extractText(
    isValidElement<{ children?: ReactNode }>(codeChild)
      ? codeChild.props.children
      : children,
  ).replace(/\n$/, "");

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(rawCode);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="code-block">
      <div className="code-block-header">
        <span className="code-block-lang">{language}</span>
        <button
          type="button"
          className="code-copy-btn"
          onClick={handleCopy}
          aria-label="Copy code"
        >
          {copied ? (
            <>
              <Check size={13} />
              <span>Copied</span>
            </>
          ) : (
            <>
              <Copy size={13} />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>
      <pre>{children}</pre>
    </div>
  );
}

const STARTER_PROMPTS = [
  "Write a FastAPI SSE streaming endpoint example in Python",
  "Explain async/await vs threads for local I/O tasks",
  "Draft a TypeScript generic helper for debouncing a callback",
];

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function AttachmentKindIcon({ kind }: { kind: AttachmentKind }) {
  if (kind === "image") return <ImageIcon size={14} />;
  if (kind === "video") return <Film size={14} />;
  if (kind === "text") return <FileCode size={14} />;
  return <FileText size={14} />;
}

function inferKindFromFile(file: File): AttachmentKind {
  if (file.type.startsWith("image/")) return "image";
  if (file.type.startsWith("video/")) return "video";
  if (file.type.startsWith("text/") || /\.(md|py|js|jsx|ts|tsx|json|csv|yml|yaml|toml|sh|css|html|sql|txt)$/i.test(file.name)) {
    return "text";
  }
  return "document";
}

function extractEditProposals(content: string): {
  cleanMarkdown: string;
  proposals: EditProposalInput[];
} {
  const proposals: EditProposalInput[] = [];
  const regex = /```wingman-edit-proposal\s*\n([\s\S]*?)```/g;
  const cleanMarkdown = content.replace(regex, (_match, rawJson: string) => {
    try {
      const parsed = JSON.parse(rawJson.trim()) as Partial<EditProposalInput>;
      if (
        typeof parsed.attachment_id === "string" &&
        typeof parsed.proposed_content === "string"
      ) {
        proposals.push({
          attachment_id: parsed.attachment_id,
          summary:
            typeof parsed.summary === "string" && parsed.summary.trim()
              ? parsed.summary.trim()
              : "Proposed copy edit",
          proposed_content: parsed.proposed_content,
        });
        return "";
      }
    } catch {
      // Leave malformed or still-streaming JSON block untouched until complete
    }
    return _match;
  });
  return { cleanMarkdown: cleanMarkdown.trim(), proposals };
}

const ACCEPTED_FILE_TYPES =
  "text/*,.md,.markdown,.py,.js,.jsx,.ts,.tsx,.json,.csv,.tsv,.yaml,.yml,.toml,.ini,.sh,.html,.css,.sql,.xml,.log,.pdf,.docx,.doc,.rtf,image/*,video/*";

export function ChatWindow({
  messages,
  streaming,
  error,
  activeModel,
  pendingAttachments,
  visionWarning,
  onAttachFiles,
  onRemoveAttachment,
  onDismissVisionWarning,
  onReviewEditProposal,
  onSend,
  onStop,
}: ChatWindowProps) {
  const [input, setInput] = useState("");
  const [dragOver, setDragOver] = useState(false);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const shouldStickToBottomRef = useRef(true);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el || !shouldStickToBottomRef.current) return;
    el.scrollTop = el.scrollHeight;
  }, [messages, streaming]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 180)}px`;
  }, [input]);

  const handleScroll = () => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    shouldStickToBottomRef.current = distanceFromBottom < 80;
  };

  const hasReadyAttachments = pendingAttachments.some((a) => a.status === "ready");
  const isUploadingAttachments = pendingAttachments.some((a) => a.status === "uploading");

  const submit = () => {
    const trimmed = input.trim();
    if ((!trimmed && !hasReadyAttachments) || streaming || isUploadingAttachments) return;
    shouldStickToBottomRef.current = true;
    onSend(trimmed || "Please review the attached file(s).");
    setInput("");
  };

  const handleFileInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    const files = event.target.files ? Array.from(event.target.files) : [];
    if (files.length > 0) {
      onAttachFiles(files);
    }
    event.target.value = "";
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>) => {
    if (event.dataTransfer?.types.includes("Files")) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
      setDragOver(true);
    }
  };

  const handleDragLeave = (event: DragEvent<HTMLDivElement>) => {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setDragOver(false);
    }
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragOver(false);
    const files = event.dataTransfer?.files ? Array.from(event.dataTransfer.files) : [];
    if (files.length > 0) {
      onAttachFiles(files);
    }
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  };

  return (
    <div className="chat-window">
      <div
        className="messages-scroll"
        ref={scrollContainerRef}
        onScroll={handleScroll}
      >
        {messages.length === 0 ? (
          <div className="empty-state">
            <div className="empty-icon">
              <img
                src="./icon.png"
                alt="Wingman"
                className="empty-icon-img"
              />
            </div>
            <h1>Wingman</h1>
            <p>
              Private local chat powered by Ollama (<code>{activeModel}</code>).
              All conversations stay on your Mac under{" "}
              <code>data/conversations/</code>.
            </p>
            <div className="starter-grid">
              {STARTER_PROMPTS.map((prompt) => (
                <button
                  key={prompt}
                  type="button"
                  className="starter-card"
                  onClick={() => onSend(prompt)}
                >
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="messages-inner">
            {messages.map((message, index) => {
              const isLast = index === messages.length - 1;
              const showCursor =
                streaming && isLast && message.role === "assistant";
              return (
                <article
                  key={`${index}-${message.role}`}
                  className={`message message--${message.role}`}
                >
                  <div className="message-role">
                    {message.role === "user" ? "You" : "Wingman"}
                  </div>
                  <div className="message-body">
                    {message.role === "assistant" ? (
                      (() => {
                        const { cleanMarkdown, proposals } = extractEditProposals(
                          message.content,
                        );
                        return (
                          <>
                            <div className={`markdown ${showCursor ? "is-streaming" : ""}`}>
                              {cleanMarkdown ? (
                                <ReactMarkdown
                                  remarkPlugins={[remarkGfm]}
                                  rehypePlugins={[rehypeHighlight]}
                                  components={{
                                    pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
                                  }}
                                >
                                  {cleanMarkdown}
                                </ReactMarkdown>
                              ) : proposals.length > 0 ? null : (
                                <span className="thinking-dots">Thinking…</span>
                              )}
                            </div>
                            {proposals.length > 0 && (
                              <div className="edit-proposals-list">
                                {proposals.map((prop, pIdx) => (
                                  <div key={`${prop.attachment_id}-${pIdx}`} className="edit-proposal-card">
                                    <div className="edit-proposal-info">
                                      <FileDiff size={15} />
                                      <div>
                                        <div className="edit-proposal-title">
                                          Proposed Copy Edit Ready for Review
                                        </div>
                                        <div className="edit-proposal-summary">
                                          {prop.summary}
                                        </div>
                                      </div>
                                    </div>
                                    <button
                                      type="button"
                                      className="btn-primary btn-sm"
                                      onClick={() => onReviewEditProposal(prop)}
                                    >
                                      Review Diff &amp; Save Copy
                                    </button>
                                  </div>
                                ))}
                              </div>
                            )}
                          </>
                        );
                      })()
                    ) : (
                      <>
                        {message.attachments && message.attachments.length > 0 && (
                          <div className="message-attachments">
                            {message.attachments.map((att) => (
                              <div key={att.id} className="message-attachment-pill">
                                {att.kind === "image" && att.previewUrl ? (
                                  <img
                                    src={att.previewUrl}
                                    alt={att.filename}
                                    className="attachment-thumb"
                                  />
                                ) : (
                                  <AttachmentKindIcon kind={att.kind} />
                                )}
                                <span>{att.filename}</span>
                              </div>
                            ))}
                          </div>
                        )}
                        <div className="user-text">{message.content}</div>
                      </>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>

      <div className="composer-region">
        {error && (
          <div className="inline-error" role="alert">
            {error}
          </div>
        )}
        {visionWarning && (
          <div className="inline-notice" role="status">
            <span>{visionWarning}</span>
            <button
              type="button"
              className="inline-notice-close"
              onClick={onDismissVisionWarning}
              aria-label="Dismiss notice"
            >
              <X size={13} />
            </button>
          </div>
        )}

        {pendingAttachments.length > 0 && (
          <div className="composer-attachments" aria-label="Attached files">
            {pendingAttachments.map((item) => {
              const kind = item.meta?.kind ?? inferKindFromFile(item.file);
              return (
                <div
                  key={item.localId}
                  className={`attachment-chip ${item.status === "error" ? "attachment-chip--error" : ""}`}
                >
                  {item.previewUrl ? (
                    <img
                      src={item.previewUrl}
                      alt={item.file.name}
                      className="attachment-thumb"
                    />
                  ) : (
                    <span className="attachment-icon">
                      <AttachmentKindIcon kind={kind} />
                    </span>
                  )}
                  <div className="attachment-chip-meta">
                    <span className="attachment-chip-name" title={item.file.name}>
                      {item.file.name}
                    </span>
                    <span className="attachment-chip-sub">
                      {item.status === "uploading"
                        ? "Uploading…"
                        : item.status === "error"
                          ? item.error ?? "Upload failed"
                          : formatBytes(item.file.size)}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="attachment-remove"
                    onClick={() => onRemoveAttachment(item.localId)}
                    aria-label={`Remove ${item.file.name}`}
                    title={`Remove ${item.file.name}`}
                  >
                    <X size={13} />
                  </button>
                </div>
              );
            })}
          </div>
        )}

        <div
          className={`composer-box ${dragOver ? "composer-box--dragover" : ""}`}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
        >
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept={ACCEPTED_FILE_TYPES}
            className="sr-only"
            onChange={handleFileInputChange}
          />
          <textarea
            ref={textareaRef}
            className="composer-input"
            placeholder={
              dragOver
                ? "Drop files, images, or videos to attach…"
                : "Ask Wingman anything… (Enter to send, Shift+Enter for newline)"
            }
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            rows={1}
            disabled={streaming}
          />
          <button
            type="button"
            className="btn-attach"
            onClick={() => fileInputRef.current?.click()}
            disabled={streaming}
            aria-label="Attach files, images, or videos"
            title="Attach files, images, or videos"
          >
            <Plus size={16} />
          </button>
          {streaming ? (
            <button
              type="button"
              className="btn-send btn-stop"
              onClick={onStop}
              aria-label="Stop generating"
              title="Stop generating"
            >
              <Square size={15} fill="currentColor" />
            </button>
          ) : (
            <button
              type="button"
              className="btn-send"
              onClick={submit}
              disabled={(!input.trim() && !hasReadyAttachments) || isUploadingAttachments}
              aria-label="Send message"
              title="Send message"
            >
              <Send size={15} />
            </button>
          )}
        </div>
        <div className="composer-hint">
          <Paperclip size={11} className="composer-hint-icon" /> Drag &amp; drop or click{" "}
          <code>+</code> to attach docs, code, images, or videos · Bound to{" "}
          <code>127.0.0.1</code>
        </div>
      </div>
    </div>
  );
}
