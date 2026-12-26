import { useEffect, useState } from "react";
import { AlertTriangle, Send, ShieldCheck, X } from "lucide-react";
import { prepareGeminiEscalation, sendGeminiEscalation } from "../api";
import type { GeminiPrepareResult, GeminiSendResult } from "../types";

interface ApprovalModalProps {
  open: boolean;
  initialPrompt: string;
  hasWatchFrame: boolean;
  onClose: () => void;
  onComplete: (sentPrompt: string, result: GeminiSendResult) => void;
}

export function ApprovalModal({
  open,
  initialPrompt,
  hasWatchFrame,
  onClose,
  onComplete,
}: ApprovalModalProps) {
  const [prompt, setPrompt] = useState("");
  const [prepared, setPrepared] = useState<GeminiPrepareResult | null>(null);
  const [imageApproved, setImageApproved] = useState(false);
  const [loading, setLoading] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let active = true;
    setLoading(true);
    setError(null);
    setImageApproved(false);

    const seed =
      initialPrompt.trim() ||
      "Help me debug or explain the current issue.";

    prepareGeminiEscalation(seed, hasWatchFrame)
      .then((res) => {
        if (!active) return;
        setPrepared(res);
        setPrompt(res.redacted_prompt);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "Failed to prepare privacy gate.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [open, initialPrompt, hasWatchFrame]);

  if (!open) return null;

  const handleApproveAndSend = async () => {
    if (!prompt.trim()) {
      setError("Prompt cannot be empty.");
      return;
    }
    setSending(true);
    setError(null);
    try {
      const attachImage = Boolean(prepared?.has_screenshot && imageApproved);
      const result = await sendGeminiEscalation({
        prompt,
        approved: true,
        attachImage,
        imageExplicitlyApproved: imageApproved,
      });
      onComplete(prompt, result);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to send to Gemini.");
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-card">
        <div className="modal-header">
          <div>
            <h2 className="modal-title">Gemini Privacy Gate</h2>
            <p className="modal-subtitle">
              Nothing leaves your Mac until you review and click Approve &amp; Send.
              {prepared
                ? ` · ${prepared.gemini_model} (max ${prepared.max_output_tokens} tokens)`
                : ""}
            </p>
          </div>
          <button
            type="button"
            className="modal-close"
            onClick={onClose}
            aria-label="Close approval modal"
          >
            <X size={18} />
          </button>
        </div>

        <div className="modal-body">
          {loading ? (
            <div className="modal-loading">Running local secret &amp; PII redaction…</div>
          ) : (
            <>
              {prepared && !prepared.gemini_configured && (
                <div className="modal-alert modal-alert--error">
                  <AlertTriangle size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
                  <code>GEMINI_API_KEY</code> is empty in <code>.env</code>. Add your key and restart the backend to send.
                </div>
              )}

              <div className="privacy-summary">
                <ShieldCheck size={15} />
                {prepared?.had_redactions ? (
                  <span>
                    Redacted locally:{" "}
                    {prepared.redactions
                      .map((r) => `${r.category} (${r.count})`)
                      .join(", ")}
                  </span>
                ) : (
                  <span>No secrets, keys, emails, or phone numbers detected.</span>
                )}
              </div>

              <label className="modal-field-label" htmlFor="gemini-prompt-input">
                Exact prompt to send (editable):
              </label>
              <textarea
                id="gemini-prompt-input"
                className="memory-textarea"
                style={{ minHeight: 180 }}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                spellCheck={false}
              />

              {prepared?.has_screenshot && prepared.screenshot_preview_data_url && (
                <div className="image-gate-box">
                  <div className="image-gate-header">
                    Screenshot blocked by default
                  </div>
                  <img
                    src={prepared.screenshot_preview_data_url}
                    alt="Watch Mode capture preview"
                    className="image-gate-preview"
                  />
                  <label className="image-gate-checkbox">
                    <input
                      type="checkbox"
                      checked={imageApproved}
                      onChange={(e) => setImageApproved(e.target.checked)}
                    />
                    <span>I explicitly approve sending this image to Gemini</span>
                  </label>
                </div>
              )}
            </>
          )}

          {error && <div className="modal-alert modal-alert--error">{error}</div>}
        </div>

        <div className="modal-footer">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn-primary"
            onClick={() => void handleApproveAndSend()}
            disabled={loading || sending}
          >
            <Send size={14} />
            <span>{sending ? "Sending…" : "Approve & Send"}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
