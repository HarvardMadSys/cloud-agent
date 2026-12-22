export interface SseFrame {
  event: string;
  data: string;
  id?: number;
}

const FRAME_END = /\r?\n\r?\n/;

/** One frame's fields; null for a comment, such as a keepalive. */
function parseFrame(raw: string): SseFrame | null {
  let event = 'message';
  let id: number | undefined;
  const dataLines: string[] = [];
  for (const line of raw.split(/\r?\n/)) {
    if (line.startsWith('event:')) event = line.slice(6).trim();
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
    else if (line.startsWith('id:')) {
      const parsed = Number(line.slice(3).trim());
      if (Number.isFinite(parsed)) id = parsed;
    }
  }
  return dataLines.length ? { event, data: dataLines.join('\n'), id } : null;
}

/** The whole frames in `buffer`, and what follows the last one. */
export function splitFrames(buffer: string): { frames: SseFrame[]; rest: string } {
  const parts = buffer.split(FRAME_END);
  const rest = parts.pop() ?? '';
  return { frames: parts.flatMap((part) => parseFrame(part) ?? []), rest };
}
