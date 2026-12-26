import { useEffect, useState } from "react";
import { Save, X } from "lucide-react";
import { fetchMemory, updateMemory } from "../api";
import type { MemoryName } from "../types";

interface MemoryEditorModalProps {
  memoryName: MemoryName | null;
  onClose: () => void;
}

export function MemoryEditorModal({
  memoryName,
  onClose,
}: MemoryEditorModalProps) {
  const [content, setContent] = useState("");
  const [filename, setFilename] = useState("");
  const [updatedAt, setUpdatedAt] = useState("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  useEffect(() => {
    if (!memoryName) return;
    let active = true;
    setLoading(true);
    setError(null);
    setStatusMessage(null);

    fetchMemory(memoryName)
      .then((doc) => {
        if (!active) return;
        setContent(doc.content);
        setFilename(doc.filename);
        setUpdatedAt(doc.updated_at);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "Failed to load file.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [memoryName]);

  if (!memoryName) return null;

  const handleSave = async () => {
    if (!content.trim()) {
      setError("File content cannot be empty.");
      return;
    }
    setSaving(true);
    setError(null);
    setStatusMessage(null);
    try {
      const saved = await updateMemory(memoryName, content);
      setContent(saved.content);
      setUpdatedAt(saved.updated_at);
      if (saved.index_warning) {
        setStatusMessage(`Saved (backup created). Indexing skipped: ${saved.index_warning}`);
      } else {
        setStatusMessage("Saved, backed up to data/backups/, and indexed.");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save changes.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true">
      <div className="modal-card">
        <div className="modal-header">
          <div>
            <h2 className="modal-title">{filename || `${memoryName}.md`}</h2>
            <p className="modal-subtitle">
              {memoryName === "memory"
                ? "Persistent facts & preferences injected into the system prompt."
                : "Learned voice, grammar, punctuation & rhythm profile."}
              {updatedAt ? ` · Updated ${new Date(updatedAt).toLocaleString()}` : ""}
            </p>
          </div>
          <button
            type="button"
            className="modal-close"
            onClick={onClose}
            aria-label="Close editor"
          >
            <X size={18} />
          </button>
        </div>

        <div className="modal-body">
          {loading ? (
            <div className="modal-loading">Loading Markdown…</div>
          ) : (
            <textarea
              className="memory-textarea"
              value={content}
              onChange={(e) => setContent(e.target.value)}
              spellCheck={false}
            />
          )}
          {error && <div className="modal-alert modal-alert--error">{error}</div>}
          {statusMessage && (
            <div className="modal-alert modal-alert--ok">{statusMessage}</div>
          )}
        </div>

        <div className="modal-footer">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Close
          </button>
          <button
            type="button"
            className="btn-primary"
            onClick={() => void handleSave()}
            disabled={loading || saving}
          >
            <Save size={14} />
            <span>{saving ? "Saving…" : "Save changes"}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
