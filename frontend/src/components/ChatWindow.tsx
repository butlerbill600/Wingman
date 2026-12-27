import {
  Children,
  isValidElement,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";
import { Check, Copy, Send, Square } from "lucide-react";
import type { ChatMessage } from "../types";

interface ChatWindowProps {
  messages: ChatMessage[];
  streaming: boolean;
  error: string | null;
  activeModel: string;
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

export function ChatWindow({
  messages,
  streaming,
  error,
  activeModel,
  onSend,
  onStop,
}: ChatWindowProps) {
  const [input, setInput] = useState("");
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const shouldStickToBottomRef = useRef(true);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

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

  const submit = () => {
    const trimmed = input.trim();
    if (!trimmed || streaming) return;
    shouldStickToBottomRef.current = true;
    onSend(trimmed);
    setInput("");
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
                      <div className={`markdown ${showCursor ? "is-streaming" : ""}`}>
                        {message.content ? (
                          <ReactMarkdown
                            remarkPlugins={[remarkGfm]}
                            rehypePlugins={[rehypeHighlight]}
                            components={{
                              pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
                            }}
                          >
                            {message.content}
                          </ReactMarkdown>
                        ) : (
                          <span className="thinking-dots">Thinking…</span>
                        )}
                      </div>
                    ) : (
                      <div className="user-text">{message.content}</div>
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
        <div className="composer-box">
          <textarea
            ref={textareaRef}
            className="composer-input"
            placeholder="Ask Wingman anything… (Enter to send, Shift+Enter for newline)"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            rows={1}
            disabled={streaming}
          />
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
              disabled={!input.trim()}
              aria-label="Send message"
              title="Send message"
            >
              <Send size={15} />
            </button>
          )}
        </div>
        <div className="composer-hint">
          Localhost only · Bound to <code>127.0.0.1</code>
        </div>
      </div>
    </div>
  );
}
