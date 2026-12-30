import { cutText } from '@/lib/cutText';
import { asText } from '@/lib/payload';

/** How much of a text is read for its line, so that a long one is not read again as it grows. */
const READ = 4_000;

/** A text, or a value as JSON, as a single trimmed line. */
export function preview(value: unknown, limit = 160): string {
  const text = asText(value).slice(0, READ).replace(/\s+/g, ' ').trim();
  return text.length > limit ? `${cutText(text, limit - 1)}…` : text;
}
