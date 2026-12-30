/**
 * Extracts structured verification URLs and one-time device codes from an unmodified agent CLI's
 * live terminal output so the web UI can render a clean guided card above the raw PTY stream.
 */

export type SignInFlowKind = 'device-code' | 'paste-code';

export interface ParsedCliSignIn {
  /** Official vendor verification URL extracted from CLI stdout, verified against allowlist. */
  url: string | null;
  /** One-time user code printed by device-code flows (e.g. `ABCD-1234`), when present. */
  code: string | null;
  /** ANSI-stripped terminal text for the collapsible raw output drawer. */
  cleanText: string;
}

const FLOW_KIND: Readonly<Record<string, SignInFlowKind>> = {
  codex: 'device-code',
  grok: 'device-code',
  muse: 'device-code',
  'claude-code': 'paste-code',
  antigravity: 'paste-code',
};

/** Official vendor host suffixes allowed for one-click sign-in links per runtime. */
const ALLOWED_HOSTS: Readonly<Record<string, readonly string[]>> = {
  grok: ['grok.com', 'x.ai'],
  codex: ['openai.com', 'chatgpt.com'],
  muse: ['meta.ai', 'meta.com', 'facebook.com'],
  'claude-code': ['claude.ai', 'anthropic.com'],
  antigravity: ['accounts.google.com', 'google.com', 'antigravity.google'],
};

// Matches ANSI CSI (`\x1b[...`), OSC (`\x1b]...\x07` or `\x1b\\`), and single-character ESC.
const ANSI_PATTERN =
  // eslint-disable-next-line no-control-regex
  /\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])/g;

const URL_PATTERN = /https:\/\/[^\s"'<>()[\]]+/g;
const TRAILING_PUNCTUATION = /[.,;:!?]+$/;

// Common device-code renderings printed by OpenAI Codex, xAI Grok Build, and Meta Muse CLIs:
// e.g. `Enter code: ABCD-1234`, `one-time code: A1B2-C3D4`, or standalone `ABCD-EFGH`.
// The code is in capitals, so a sentence such as "The code expires in 15 minutes" names none.
const LABELED_CODE_PATTERN =
  /(?:[Cc]ode|CODE)\s*[:：]?\s*([A-Z0-9]{3,5}-[A-Z0-9]{3,5}|[A-Z0-9]{6,10})\b/;
// A line with nothing but the code, as Codex and Grok Build print it. It can be letters alone.
const CODE_LINE_PATTERN = /^[ \t]*([A-Z0-9]{4}-[A-Z0-9]{4,5})[ \t]*$/m;
const HYPHENATED_CODE_PATTERN = /\b([A-Z0-9]{4}-[A-Z0-9]{4,5})\b/;

export function signInFlowKind(runtime: string): SignInFlowKind {
  return FLOW_KIND[runtime] ?? 'device-code';
}

export function stripAnsi(raw: string): string {
  return raw.replace(ANSI_PATTERN, '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
}

function isAllowedVendorUrl(runtime: string, candidate: string): boolean {
  const allowed = ALLOWED_HOSTS[runtime];
  if (!allowed) return false;
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== 'https:') return false;
    const host = parsed.hostname.toLowerCase();
    return allowed.some((suffix) => host === suffix || host.endsWith(`.${suffix}`));
  } catch {
    return false;
  }
}

/**
 * Extract the latest allowed vendor URL and (for device-code CLIs) one-time code from PTY output.
 * Lines wrapped across narrow terminal columns are handled by scanning both raw and unwrapped text.
 */
export function parseCliSignInOutput(runtime: string, rawText: string): ParsedCliSignIn {
  const cleanText = stripAnsi(rawText);
  // Join hard-wrapped OAuth URL continuations when a query URL wraps across 2+ terminal lines
  // onto lines with no spaces (never joining a normal prose line like "Enter code:").
  let unwrapped = cleanText;
  for (let pass = 0; pass < 6; pass += 1) {
    const next = unwrapped.replace(
      /(https:\/\/[^\s]*[?&=][^\s]*)\n([^\s]+)(?=\n|$)/g,
      (match, left, right) =>
        /^[A-Za-z0-9._~:/?#[\]@!$&'()*+,;=%-]+$/.test(right) && !right.startsWith('http')
          ? `${left}${right}`
          : match,
    );
    if (next === unwrapped) break;
    unwrapped = next;
  }

  let url: string | null = null;
  for (const source of [unwrapped, cleanText]) {
    const matches = source.match(URL_PATTERN) ?? [];
    for (const raw of matches) {
      const candidate = raw.replace(TRAILING_PUNCTUATION, '');
      if (isAllowedVendorUrl(runtime, candidate)) {
        url = candidate;
      }
    }
    if (url) break;
  }

  let code: string | null = null;
  if (signInFlowKind(runtime) === 'device-code') {
    // Strip URLs before scanning for codes so query parameters never masquerade as a user code.
    const withoutUrls = cleanText.replace(URL_PATTERN, ' ');
    const line = withoutUrls.match(CODE_LINE_PATTERN);
    const labeled = withoutUrls.match(LABELED_CODE_PATTERN);
    if (line?.[1]) {
      code = line[1];
    } else if (labeled?.[1]) {
      code = labeled[1];
    } else {
      const hyphenated = withoutUrls.match(HYPHENATED_CODE_PATTERN);
      if (hyphenated?.[1] && /[A-Z]/.test(hyphenated[1]) && /[0-9]/.test(hyphenated[1])) {
        code = hyphenated[1].toUpperCase();
      }
    }
  }

  return { url, code, cleanText };
}
