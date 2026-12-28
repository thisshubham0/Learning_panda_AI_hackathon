import { useRef, useState } from 'react';
import { FileText, Play, Square, Upload, X, Sparkles } from 'lucide-react';

interface InputPanelProps {
  text: string;
  onTextChange: (value: string) => void;
  files: File[];
  onFilesChange: (files: File[]) => void;
  onSubmit: () => void;
  onStop: () => void;
  isRunning: boolean;
  maxClaims: number;
}

const SAMPLE_TEXT = `The James Webb Space Telescope launched on December 25, 2021, as a collaboration between NASA, ESA, and the Canadian Space Agency. It orbits the Sun near the Earth-Sun L2 Lagrange point, about 1.5 million kilometers from Earth. In contrast, the Apollo 11 mission landed humans on the Moon in July 1972. One calculation suggests that 15% of 240 is 42. According to the study doi 10.9999/fake-space-study-2099, solar panels double their output during lunar eclipses. Many astronomers consider deep-field infrared images the most breathtaking photographs ever produced. Interestingly, teaching at the University of Oxford began before the founding of the Aztec Empire. Finally, the official mission page is documented at https://science.nasa.gov/mission/webb/.`;

export function InputPanel({
  text,
  onTextChange,
  files,
  onFilesChange,
  onSubmit,
  onStop,
  isRunning,
  maxClaims,
}: InputPanelProps) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  const wordCount = text.trim() ? text.trim().split(/\s+/).length : 0;

  const addFiles = (incoming: FileList | null) => {
    if (!incoming) return;
    const allowed = ['.txt', '.md', '.pdf'];
    const next = [...files];
    for (const file of Array.from(incoming)) {
      const lower = file.name.toLowerCase();
      if (!allowed.some((ext) => lower.endsWith(ext))) continue;
      if (next.length >= 5) break;
      if (!next.some((f) => f.name === file.name && f.size === file.size)) {
        next.push(file);
      }
    }
    onFilesChange(next);
  };

  const removeFile = (idx: number) => {
    onFilesChange(files.filter((_, i) => i !== idx));
  };

  return (
    <section
      aria-label="Input text and reference documents"
      className="bg-white border border-[#e5e5e0] rounded-xl p-5 shadow-[0_1px_2px_rgba(17,24,39,0.03)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
        <div>
          <h2 className="text-[15px] font-semibold text-[#111827] tracking-tight">
            AI-Generated Text
          </h2>
          <p className="text-xs text-[#525866]">
            Paste any draft answer. Atomic claims are extracted (max {maxClaims}), checked, and cited.
          </p>
        </div>
        <button
          id="load-sample-btn"
          type="button"
          onClick={() => onTextChange(SAMPLE_TEXT)}
          disabled={isRunning}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#374151] bg-[#f1f1ed] hover:bg-[#e7e7e1] disabled:opacity-50 px-3 py-1.5 rounded-lg transition-colors cursor-pointer"
        >
          <Sparkles className="w-3.5 h-3.5" />
          Load mixed sample
        </button>
      </div>

      <textarea
        id="input-text"
        value={text}
        onChange={(e) => onTextChange(e.target.value)}
        placeholder="Paste an AI-generated paragraph to fact-check claims, math, citations, and internal contradictions..."
        rows={6}
        className="w-full resize-y rounded-lg border border-[#e5e5e0] bg-[#fafaf8] px-3.5 py-3 text-[14px] leading-relaxed text-[#111827] placeholder:text-[#767d8b] focus:border-[#111827] focus:bg-white focus:outline-none transition-colors"
      />

      {/* Document dropzone + file chips */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          addFiles(e.dataTransfer.files);
        }}
        className={`mt-3 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-dashed px-3.5 py-2.5 transition-colors ${
          dragging ? 'border-[#111827] bg-[#f1f1ed]' : 'border-[#d4d4cc] bg-[#fafaf8]'
        }`}
      >
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <Upload className="w-4 h-4 text-[#525866] shrink-0" />
          <span className="text-xs text-[#525866]">
            Optional reference docs (checked first via BM25):
          </span>
          <button
            id="upload-doc-btn"
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={isRunning || files.length >= 5}
            className="text-xs font-medium text-[#111827] underline underline-offset-2 hover:text-[#374151] disabled:opacity-40 cursor-pointer"
          >
            Choose .txt, .md, or .pdf
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".txt,.md,.pdf"
            multiple
            className="hidden"
            onChange={(e) => {
              addFiles(e.target.files);
              e.target.value = '';
            }}
          />
        </div>
        <span className="mono text-[11px] text-[#767d8b]">
          {files.length}/5 files · {wordCount} words
        </span>
      </div>

      {files.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-2">
          {files.map((file, idx) => (
            <span
              key={`${file.name}-${file.size}`}
              className="inline-flex items-center gap-1.5 rounded-md bg-[#f1f1ed] border border-[#e5e5e0] px-2.5 py-1 text-xs text-[#111827]"
            >
              <FileText className="w-3.5 h-3.5 text-[#525866]" />
              <span className="max-w-[180px] truncate">{file.name}</span>
              <span className="mono text-[10px] text-[#767d8b]">
                {(file.size / 1024).toFixed(1)}KB
              </span>
              <button
                type="button"
                aria-label={`Remove ${file.name}`}
                onClick={() => removeFile(idx)}
                className="text-[#767d8b] hover:text-[#b42318] cursor-pointer"
              >
                <X className="w-3 h-3" />
              </button>
            </span>
          ))}
        </div>
      )}

      <div className="mt-4 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3 text-[11px] text-[#767d8b]">
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-[#0f7a48]" /> Supported
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-[#b42318]" /> Error / Contradicted
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-[#b54708]" /> Needs review / Unverified
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full bg-[#667085]" /> Opinion
          </span>
        </div>

        {isRunning ? (
          <button
            id="stop-btn"
            type="button"
            onClick={onStop}
            className="inline-flex items-center gap-2 rounded-lg bg-[#b42318] hover:bg-[#912018] text-white text-sm font-medium px-4 py-2 transition-colors cursor-pointer"
          >
            <Square className="w-3.5 h-3.5 fill-current" />
            Stop
          </button>
        ) : (
          <button
            id="verify-btn"
            type="button"
            onClick={onSubmit}
            disabled={!text.trim()}
            className="inline-flex items-center gap-2 rounded-lg bg-[#111827] hover:bg-[#1f2937] disabled:opacity-40 text-white text-sm font-medium px-4 py-2 transition-colors cursor-pointer"
          >
            <Play className="w-3.5 h-3.5 fill-current" />
            Verify Claims
          </button>
        )}
      </div>
    </section>
  );
}
