import { ENGLISH } from '@/lib/i18n/english';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';

const english: Translator = (key) => ENGLISH[key];

/** The language on screen, once the LocaleProvider has named it; English on the server. */
let speak: Translator = english;

/** The function it returns goes back to English, unless another `t` took over since. */
export function speakErrorsIn(t: Translator): () => void {
  speak = t;
  return () => {
    if (speak === t) speak = english;
  };
}

// Copy for the codes the client assigns itself; a code the control plane sends shows its own
// message. Read when used, in the language on screen.
export const ERROR_MESSAGES: Readonly<Record<string, string>> = {
  get RATE_LIMIT_EXCEEDED() {
    return speak('common.tooManyRequests');
  },

  get NETWORK_ERROR() {
    return speak('common.networkError');
  },
  get TIMEOUT_ERROR() {
    return speak('common.timedOut');
  },
  get SERVICE_UNAVAILABLE() {
    return speak('common.unavailable');
  },
  get SERVER_ERROR() {
    return speak('common.serverError');
  },

  get UNKNOWN_ERROR() {
    return speak('common.unknownError');
  },
};

// For responses whose body is not JSON, typically an edge proxy's page. Never NETWORK_ERROR: a
// response arrived.
const TIMEOUT_STATUSES = new Set([408, 504, 522, 524, 598]);
const UNAVAILABLE_STATUSES = new Set([502, 503, 521, 523]);

export function httpStatusToErrorCode(status: number): string {
  if (status === 429) return 'RATE_LIMIT_EXCEEDED';
  if (TIMEOUT_STATUSES.has(status)) return 'TIMEOUT_ERROR';
  if (UNAVAILABLE_STATUSES.has(status)) return 'SERVICE_UNAVAILABLE';
  if (status >= 500) return 'SERVER_ERROR';
  // Keep the raw HTTP context of, say, a 413 page.
  return 'UNKNOWN_ERROR';
}

/**
 * Whether the client gives errors this code itself; `UNKNOWN_ERROR` also carries sentences the
 * service sent. Codes come from response bodies, so only own entries count: `__proto__` must not
 * find Object.prototype.
 */
function clientWorded(code: unknown): code is string {
  return (
    typeof code === 'string' && code !== 'UNKNOWN_ERROR' && Object.hasOwn(ERROR_MESSAGES, code)
  );
}

export function getErrorMessage(error: unknown): string {
  if (error instanceof APIError && error.wording) return speak(error.wording);
  if (!(error instanceof Error)) return ERROR_MESSAGES.UNKNOWN_ERROR;
  const { code } = error as Error & { code?: unknown };
  if (clientWorded(code)) return ERROR_MESSAGES[code];
  return error.message || ERROR_MESSAGES.UNKNOWN_ERROR;
}

/**
 * Null when the message is blank, made up by the client for a code it assigned itself ("HTTP
 * 502: "), or the bundler's for a script that did not load, which names its file.
 */
export function ownWords(cause: unknown): string | null {
  if (cause instanceof APIError && cause.wording) return speak(cause.wording);
  if (!(cause instanceof Error) || !cause.message.trim() || cause.name === 'ChunkLoadError') {
    return null;
  }
  return clientWorded((cause as Error & { code?: unknown }).code) ? null : cause.message;
}

/** The request got no answer at all, which the reader can do something about. */
export function noAnswer(cause: unknown): boolean {
  return cause instanceof Error && (cause as Error & { code?: unknown }).code === 'NETWORK_ERROR';
}

/**
 * For a page that keeps its words as text; one that keeps a `Message` uses `failure()` from
 * translate.ts, which follows the same rule.
 */
export function failureText(cause: unknown, fallback: string): string {
  return ownWords(cause) ?? (noAnswer(cause) ? ERROR_MESSAGES.NETWORK_ERROR : fallback);
}

export class APIError extends Error {
  /** The client's own words for this refusal, in place of the service's English sentence. */
  wording?: TranslationKey;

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

/** What the client refuses itself, before anything is sent, in words of its own. */
export class Refusal extends APIError {
  constructor(public wording: TranslationKey) {
    super('refused_here', english(wording));
  }
}

/**
 * For a request's `.catch`: give a refusal whose code `refusals` names the client's own words, then
 * throw it on. Codes are an endpoint's own, so each call passes its table.
 */
export function worded(refusals: Readonly<Record<string, TranslationKey>>) {
  return (cause: unknown): never => {
    if (cause instanceof APIError && Object.hasOwn(refusals, cause.code)) {
      cause.wording = refusals[cause.code];
    }
    throw cause;
  };
}
