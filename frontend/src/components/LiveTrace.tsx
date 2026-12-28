import { CheckCircle2, Circle, Loader2 } from 'lucide-react';
import type { StageStatus } from '../types';

interface LiveTraceProps {
  stages: StageStatus[];
  extractedCount: number;
  streamedCount: number;
  isRunning: boolean;
}

export function LiveTrace({
  stages,
  extractedCount,
  streamedCount,
  isRunning,
}: LiveTraceProps) {
  const hasActivity = isRunning || stages.some((s) => s.state !== 'idle');
  if (!hasActivity) return null;

  return (
    <section
      aria-label="Live pipeline trace"
      className="bg-white border border-[#e5e5e0] rounded-xl px-5 py-3.5 shadow-[0_1px_2px_rgba(17,24,39,0.03)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
        <span className="text-xs font-semibold uppercase tracking-wider text-[#525866]">
          Live Pipeline Trace
        </span>
        {extractedCount > 0 && (
          <span className="mono text-xs text-[#525866]">
            {streamedCount}/{extractedCount} claims resolved
          </span>
        )}
      </div>

      <ol className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
        {stages.map((stage, idx) => {
          const isRunningStage = stage.state === 'running';
          const isDone = stage.state === 'done';
          return (
            <li
              key={stage.key}
              className={`flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-xs transition-colors ${
                isRunningStage
                  ? 'border-[#111827] bg-[#f7f7f5] text-[#111827]'
                  : isDone
                    ? 'border-[#d8ebe0] bg-[#f4fbf7] text-[#0f7a48]'
                    : 'border-[#e5e5e0] bg-white text-[#767d8b]'
              }`}
            >
              <span className="inline-flex items-center gap-1.5 min-w-0">
                {isRunningStage ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
                ) : isDone ? (
                  <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                ) : (
                  <Circle className="w-3.5 h-3.5 shrink-0" />
                )}
                <span className="font-medium truncate">
                  {idx + 1}. {stage.label}
                </span>
              </span>
              {typeof stage.duration_ms === 'number' && (
                <span className="mono text-[10px] shrink-0 opacity-80">
                  {stage.duration_ms >= 1000
                    ? `${(stage.duration_ms / 1000).toFixed(2)}s`
                    : `${Math.round(stage.duration_ms)}ms`}
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
