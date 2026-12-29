import { Check, FileDiff, ShieldCheck, X } from "lucide-react";
import type { EditProposalResponse } from "../types";

interface AttachmentEditModalProps {
  proposal: EditProposalResponse | null;
  saving: boolean;
  error: string | null;
  onApprove: () => void;
  onCancel: () => void;
}

export function AttachmentEditModal({
  proposal,
  saving,
  error,
  onApprove,
  onCancel,
}: AttachmentEditModalProps) {
  if (!proposal) return null;

  const diffLines = proposal.diff.split("\n");

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Review file copy edit">
      <div className="modal-card modal-card--wide">
        <div className="modal-header">
          <div className="modal-title-group">
            <FileDiff size={18} />
            <div>
              <h2>Review Proposed Copy Edit</h2>
              <p className="modal-subtitle">
                Original: <code>{proposal.original_filename}</code> → New copy:{" "}
                <code>{proposal.copy_filename}</code>
              </p>
            </div>
          </div>
          <button
            type="button"
            className="btn-icon"
            onClick={onCancel}
            disabled={saving}
            aria-label="Close review modal"
          >
            <X size={16} />
          </button>
        </div>

        <div className="modal-body">
          <div className="edit-safety-banner">
            <ShieldCheck size={16} />
            <span>
              Original file remains untouched at <code>{proposal.original_path}</code>.
              Approving will save a new versioned copy and record both versions in memory.
            </span>
          </div>

          {proposal.summary && (
            <div className="edit-summary-line">
              <strong>Summary:</strong> {proposal.summary}
            </div>
          )}

          {error && (
            <div className="inline-error" role="alert">
              {error}
            </div>
          )}

          <div className="diff-viewer" role="region" aria-label="Proposed file diff">
            {diffLines.map((line, index) => {
              let lineClass = "diff-line";
              if (line.startsWith("+") && !line.startsWith("+++")) {
                lineClass += " diff-line--add";
              } else if (line.startsWith("-") && !line.startsWith("---")) {
                lineClass += " diff-line--del";
              } else if (line.startsWith("@@") || line.startsWith("---") || line.startsWith("+++")) {
                lineClass += " diff-line--hunk";
              }
              return (
                <div key={index} className={lineClass}>
                  {line || " "}
                </div>
              );
            })}
          </div>
        </div>

        <div className="modal-footer">
          <button
            type="button"
            className="btn-secondary"
            onClick={onCancel}
            disabled={saving}
          >
            Cancel
          </button>
          <button
            type="button"
            className="btn-primary"
            onClick={onApprove}
            disabled={saving}
          >
            <Check size={14} />
            <span>{saving ? "Saving Copy…" : "Approve / Save Copy"}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
