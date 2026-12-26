import { useState } from "react";
import { Eye, EyeOff, Play, ShieldAlert, Sparkles, Square } from "lucide-react";
import type { WatchStatus } from "../types";

interface WatchModeBarProps {
  status: WatchStatus;
  busy: boolean;
  error: string | null;
  onStart: (region: string) => void;
  onStop: () => void;
  onResume: () => void;
  onAskGemini: () => void;
}

export function WatchModeBar({
  status,
  busy,
  error,
  onStart,
  onStop,
  onResume,
  onAskGemini,
}: WatchModeBarProps) {
  const [region, setRegion] = useState(status.region ?? "");

  return (
    <div className="watch-bar">
      <div className="watch-bar-left">
        {status.state === "watching" ? (
          <span className="watch-badge watch-badge--active">
            <span className="watch-pulse" />
            <span>Watching</span>
          </span>
        ) : status.state === "paused" ? (
          <span className="watch-badge watch-badge--paused">
            <EyeOff size={13} />
            <span>Paused</span>
          </span>
        ) : (
          <span className="watch-badge watch-badge--off">
            <Eye size={13} />
            <span>Watch Off</span>
          </span>
        )}

        {status.state === "stopped" && (
          <input
            type="text"
            className="watch-region-input"
            placeholder="Region x,y,w,h (optional)"
            value={region}
            onChange={(e) => setRegion(e.target.value)}
            title="Optional macOS screencapture region: x,y,w,h"
          />
        )}

        {status.latest_observation && status.state !== "stopped" && (
          <span
            className="watch-observation"
            title={status.latest_observation}
          >
            {status.latest_observation}
          </span>
        )}

        {(error || status.error) && (
          <span className="watch-error" title={error || status.error || ""}>
            <ShieldAlert size={13} />
            <span>{error || status.error}</span>
          </span>
        )}
      </div>

      <div className="watch-bar-actions">
        {status.state === "stopped" && (
          <button
            type="button"
            className="watch-btn"
            onClick={() => onStart(region)}
            disabled={busy}
          >
            <Eye size={13} />
            <span>Start Watch</span>
          </button>
        )}

        {status.state === "paused" && (
          <button
            type="button"
            className="watch-btn watch-btn--resume"
            onClick={onResume}
            disabled={busy}
          >
            <Play size={13} />
            <span>Resume</span>
          </button>
        )}

        {status.state !== "stopped" && (
          <button
            type="button"
            className="watch-btn watch-btn--stop"
            onClick={onStop}
            disabled={busy}
          >
            <Square size={12} fill="currentColor" />
            <span>Stop</span>
          </button>
        )}

        <button
          type="button"
          className="watch-btn watch-btn--gemini"
          onClick={onAskGemini}
          title="Review redacted prompt and escalate to Gemini"
        >
          <Sparkles size={13} />
          <span>Ask Gemini</span>
        </button>
      </div>
    </div>
  );
}
