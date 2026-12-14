import { en } from '@/lib/i18n/dictionaries/en';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';

const english: Translator = (key) => en[key];

/**
 * The language the client's own words for an error are said in: the one on
 * screen, once the LocaleProvider has named it (`speakErrorsIn`), and English
 * until then, as on the server and wherever no provider is mounted.
 */
let speak: Translator = english;

/**
 * Say the client's words for an error with `t`, the translator of the language
 * on screen. The LocaleProvider calls it whenever that language changes. The
 * function it returns goes back to English, unless another `t` took over since.
 */
export function speakErrorsIn(t: Translator): () => void {
  speak = t;
  return () => {
    if (speak === t) speak = english;
  };
}

// Product copy for the codes the client assigns itself: from a response's
// status when its body is not JSON, or from a request that never got one. A
// code the control plane sends shows its own message, and jsonOrThrow infers
// nothing from message wording.
//
// Each entry is said in the language on screen, and read when it is used, so
// code that compares a message with one compares two strings in one language.
export const ERROR_MESSAGES: Readonly<Record<string, string>> = {
  // Rate limiting
  get RATE_LIMIT_EXCEEDED() {
    return speak('common.tooManyRequests');
  },

  // Network errors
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

  // Default
  get UNKNOWN_ERROR() {
    return speak('common.unknownError');
  },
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
    if (error.wording) return speak(error.wording);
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
 * than the page's own message, and only in English. A refusal the client words
 * itself (`worded`) says the client's words, in the language on screen.
 */
export function ownWords(cause: unknown): string | null {
  if (cause instanceof APIError && cause.wording) return speak(cause.wording);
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
  /**
   * The client's own words for this refusal, said in the reader's language in
   * place of the service's English sentence. Set by `worded`, where a call
   * knows its endpoint's codes.
   */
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

/**
 * For a request's `.catch`: give a refusal whose code `refusals` names the
 * client's own words for it, then throw it on. A code is an endpoint's own, so
 * each call passes its endpoint's table, as `ProviderCallback` keeps its own;
 * a code the table does not name keeps the service's words.
 */
export function worded(refusals: Readonly<Record<string, TranslationKey>>) {
  return (cause: unknown): never => {
    if (cause instanceof APIError && Object.hasOwn(refusals, cause.code)) {
      cause.wording = refusals[cause.code];
    }
    throw cause;
  };
}
