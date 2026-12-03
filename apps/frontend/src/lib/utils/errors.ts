// Product copy for the codes the client assigns itself: from a response's
// status when its body is not JSON, or from a request that never got one. A
// code the control plane sends shows its own message, and jsonOrThrow infers
// nothing from message wording.
export const ERROR_MESSAGES: Record<string, string> = {
  // Rate limiting
  RATE_LIMIT_EXCEEDED: 'Too many requests. Please try again later',

  // Network errors
  NETWORK_ERROR: 'Network error. Please check your connection',
  TIMEOUT_ERROR: 'Request timeout. Please try again',
  SERVICE_UNAVAILABLE: 'Service temporarily unavailable. Please try again shortly',
  SERVER_ERROR: 'Server error. Please try again in a moment',

  // Default
  UNKNOWN_ERROR: 'An unknown error occurred. Please try again',
};

// Map an HTTP status to a curated error code for responses whose body is not
// JSON (typically an edge proxy / load balancer HTML error page rather than a
// structured backend error). NETWORK_ERROR is deliberately NOT used here: a
// response arrived, so the connection is fine — that code is reserved for true
// fetch() rejections (see safeFetch in lib/api/client.ts).
const TIMEOUT_STATUSES = new Set([408, 504, 522, 524, 598]);
const UNAVAILABLE_STATUSES = new Set([502, 503, 521, 523]);

export function httpStatusToErrorCode(status: number): string {
  if (status === 429) return 'RATE_LIMIT_EXCEEDED';
  if (TIMEOUT_STATUSES.has(status)) return 'TIMEOUT_ERROR';
  if (UNAVAILABLE_STATUSES.has(status)) return 'SERVICE_UNAVAILABLE';
  if (status >= 500) return 'SERVER_ERROR';
  // Non-JSON 4xx (e.g. a 413/404 HTML page): keep the raw HTTP context.
  return 'UNKNOWN_ERROR';
}

/**
 * Whether `code` is one the client gives an error itself, with words of its own
 * making: a status line for a response whose body is not JSON, or the browser's
 * words for a request that got none. `UNKNOWN_ERROR` is not: it also carries a
 * sentence the service sent with no type.
 *
 * Codes come from response bodies, so the table is read by own entry only:
 * `__proto__` must not find Object.prototype and return it as the message.
 */
function clientWorded(code: unknown): code is string {
  return (
    typeof code === 'string' && code !== 'UNKNOWN_ERROR' && Object.hasOwn(ERROR_MESSAGES, code)
  );
}

export function getErrorMessage(error: unknown): string {
  if (error instanceof APIError) {
    if (clientWorded(error.code)) return ERROR_MESSAGES[error.code];
    return error.message || ERROR_MESSAGES.UNKNOWN_ERROR;
  }

  if (error instanceof Error) {
    const errorWithCode = error as Error & { code?: string };
    if (clientWorded(errorWithCode.code)) return ERROR_MESSAGES[errorWithCode.code];
    return error.message || ERROR_MESSAGES.UNKNOWN_ERROR;
  }

  return ERROR_MESSAGES.UNKNOWN_ERROR;
}

/**
 * An error's own words: its message, or null when it has none worth showing. A
 * message that is empty or only spaces would be shown as nothing. Nor are the
 * words the client made up for a code it gave the error itself (see
 * `clientWorded`) the service's: "HTTP 502: " or "Failed to fetch" says less
 * than the page's own message, and only in English.
 */
export function ownWords(cause: unknown): string | null {
  if (!(cause instanceof Error) || !cause.message.trim()) return null;
  return clientWorded((cause as Error & { code?: unknown }).code) ? null : cause.message;
}

/**
 * Whether a request got no answer at all: the code `safeFetch` gives a fetch
 * that failed before any response arrived. The reader can do something about
 * that (check the connection), so a failure says so rather than the page's own
 * words, as `getErrorMessage` does.
 */
export function noAnswer(cause: unknown): boolean {
  return cause instanceof Error && (cause as Error & { code?: unknown }).code === 'NETWORK_ERROR';
}

/**
 * What a failure says where the page keeps its words as text: its error's own
 * words (`ownWords`), that the request got no answer (`noAnswer`), or else
 * `fallback`. A page that keeps a `Message` uses `failure()` from translate.ts,
 * which follows the same rule.
 */
export function failureText(cause: unknown, fallback: string): string {
  return ownWords(cause) ?? (noAnswer(cause) ? ERROR_MESSAGES.NETWORK_ERROR : fallback);
}

export class APIError extends Error {
  constructor(
    public code: string,
    message: string,
    public statusCode?: number,
    public details?: Record<string, unknown>,
  ) {
    super(message);
    this.name = 'APIError';
  }
}
