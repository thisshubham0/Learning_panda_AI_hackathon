import type { HealthInfo, ReviewItem, VerdictLabel } from './types';

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '');

export interface StreamCallbacks {
  onEvent: (event: string, data: Record<string, unknown>) => void;
  onError: (message: string) => void;
  onClose?: () => void;
}

export async function fetchHealth(): Promise<HealthInfo> {
  const res = await fetch(`${API_BASE}/api/health`);
  if (!res.ok) throw new Error(`Health check failed (${res.status})`);
  return res.json();
}

export async function fetchReviewQueue(status?: 'pending' | 'accepted' | 'overridden'): Promise<ReviewItem[]> {
  const url = status ? `${API_BASE}/api/review?status=${encodeURIComponent(status)}` : `${API_BASE}/api/review`;
  const res = await fetch(url);
  if (!res.ok) throw new Error(`Failed to fetch review queue (${res.status})`);
  const body = await res.json();
  return body.items ?? [];
}

export async function submitReviewAction(
  itemId: string,
  action: 'accept' | 'override',
  reviewerVerdict?: VerdictLabel,
  note = ''
): Promise<ReviewItem> {
  const res = await fetch(`${API_BASE}/api/review/${encodeURIComponent(itemId)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      action,
      reviewer_verdict: action === 'override' ? reviewerVerdict : null,
      note,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `HTTP ${res.status}` }));
    throw new Error(err.detail || `Review update failed (${res.status})`);
  }
  const body = await res.json();
  return body.item;
}

/**
 * Stream Server-Sent Events from POST /api/verify/stream.
 * Uses fetch() + ReadableStream because EventSource only supports GET.
 */
export async function streamVerification(
  text: string,
  files: File[],
  callbacks: StreamCallbacks,
  signal?: AbortSignal
): Promise<void> {
  let response: Response;
  if (files.length > 0) {
    const form = new FormData();
    form.append('text', text);
    for (const file of files) {
      form.append('files', file);
    }
    response = await fetch(`${API_BASE}/api/verify/stream`, {
      method: 'POST',
      body: form,
      signal,
    });
  } else {
    response = await fetch(`${API_BASE}/api/verify/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
      signal,
    });
  }

  if (!response.ok) {
    const err = await response.json().catch(() => ({ detail: `HTTP ${response.status}` }));
    callbacks.onError(err.detail || `Verification failed (${response.status})`);
    return;
  }

  if (!response.body) {
    callbacks.onError('Streaming response body unavailable.');
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const blocks = buffer.split('\n\n');
      buffer = blocks.pop() ?? '';

      for (const block of blocks) {
        if (!block.trim()) continue;
        let eventName = 'message';
        let dataRaw = '';
        for (const line of block.split('\n')) {
          if (line.startsWith('event:')) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith('data:')) {
            dataRaw += line.slice(5).trim();
          }
        }
        if (!dataRaw) continue;
        try {
          const parsed = JSON.parse(dataRaw);
          if (eventName === 'error') {
            callbacks.onError(parsed.message || 'Verification failed.');
          } else {
            callbacks.onEvent(eventName, parsed);
          }
        } catch {
          // Ignore malformed partial frame
        }
      }
    }
  } finally {
    callbacks.onClose?.();
  }
}
