import { useState } from "react";
import { Eye, EyeOff, Play, ShieldAlert, Sparkles, Square } from "lucide-react";
import type { DisplayInfo, WatchStatus } from "../types";

interface WatchModeBarProps {
  status: WatchStatus;
  displays: DisplayInfo[];
  selectedDisplayIndex: number;
  busy: boolean;
  error: string | null;
  onSelectDisplay: (displayIndex: number) => void;
  onStart: (region: string, displayIndex: number) => void;
  onStop: () => void;
  onResume: () => void;
  onAskGemini: () => void;
}

function formatDisplayLabel(display: DisplayInfo): string {
  const dims =
    display.width > 0 && display.height > 0
      ? ` — ${display.width}×${display.height}`
      : "";
  return `${display.name}${dims}`;
}

export function WatchModeBar({
  status,
  displays,
  selectedDisplayIndex,
  busy,
  error,
  onSelectDisplay,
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
          <>
            <select
              className="watch-display-select"
              aria-label="Select display for Watch Mode"
              value={selectedDisplayIndex}
              onChange={(e) => onSelectDisplay(Number(e.target.value))}
              title="Display to capture in Watch Mode"
            >
              {displays.map((d) => (
                <option key={`${d.id}-${d.index}`} value={d.index}>
                  {formatDisplayLabel(d)}
                </option>
              ))}
            </select>
            <input
              type="text"
              className="watch-region-input"
              placeholder="Region x,y,w,h (optional)"
              value={region}
              onChange={(e) => setRegion(e.target.value)}
              title="Optional macOS screencapture region: x,y,w,h"
            />
          </>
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
            onClick={() => onStart(region, selectedDisplayIndex)}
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
