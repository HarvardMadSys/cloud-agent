'use client';

import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import type { Translator } from '@/lib/i18n/translate';
import { formatTokens } from '@/lib/metricFormat';
import { shareText } from '../context/dashboard/DashCard';
import { HeaderSlot } from './HeaderControls';
import type { LatestRequest } from './latestRequest';
import { useLatestRequest } from './latestRequestContext';

type Level = 'normal' | 'high' | 'nearlyFull';

/** The shares of a reported window from which the meter warns. */
const HIGH_SHARE = 0.7;
const NEARLY_FULL_SHARE = 0.9;

const LEVEL_CLASS: Record<Level, string> = {
  normal: 'text-muted hover:text-foreground',
  high: 'text-status-warning',
  nearlyFull: 'text-status-error',
};

/** How full the request found the window. A compaction since then has emptied it. */
function levelOf({ tokens, window, compactedAfter }: LatestRequest): Level {
  if (tokens === null || !window || compactedAfter) return 'normal';
  const share = tokens / window;
  if (share >= NEARLY_FULL_SHARE) return 'nearlyFull';
  return share >= HIGH_SHARE ? 'high' : 'normal';
}

function levelWord(level: Level, t: Translator): string | null {
  return level === 'normal' ? null : t(`contextMeter.${level}`);
}

const FACE =
  'inline-flex h-6 items-center gap-1 whitespace-nowrap rounded-md px-1.5 text-xs tabular-nums [@media(pointer:coarse)]:min-h-11';

/** A triangle from 70% and a filled octagon from 90%: told apart by shape. */
function LevelMark({ level }: { level: 'high' | 'nearlyFull' }) {
  const full = level === 'nearlyFull';
  return (
    <svg
      aria-hidden="true"
      data-level={level}
      className="agent-conversation-meter-mark h-3 w-3 shrink-0"
      viewBox="0 0 24 24"
      fill={full ? 'currentColor' : 'none'}
      stroke="currentColor"
      strokeWidth={2.4}
      strokeLinejoin="round"
    >
      <path d={full ? 'M8 2h8l6 6v8l-6 6H8l-6-6V8z' : 'M12 3l10 18H2z'} />
    </svg>
  );
}

/**
 * The size, the reported window, the share and, from 70%, a word for how full it is. The
 * `-detail`, `-mark` and `-size` classes in `task-header.css` drop parts as the header narrows, and
 * `-short` puts a dash where the words for an unreported size do not fit.
 */
function Face({ request, level }: { request: LatestRequest; level: Level }) {
  const t = useT();
  const { tokens, window } = request;
  const word = levelWord(level, t);
  if (tokens === null) {
    return (
      <>
        <span className="agent-conversation-meter-size">{t('contextMeter.notReported')}</span>
        <span className="agent-conversation-meter-short">—</span>
        {window ? (
          <span className="agent-conversation-meter-detail">/ {formatTokens(window)}</span>
        ) : null}
      </>
    );
  }
  return (
    <>
      {level === 'normal' ? null : <LevelMark level={level} />}
      {window ? (
        <>
          <span className="agent-conversation-meter-size">{formatTokens(tokens)}</span>
          <span className="agent-conversation-meter-detail">/ {formatTokens(window)}</span>
          <span className="agent-conversation-meter-size">·</span>
          <span>{shareText(tokens, window)}</span>
        </>
      ) : (
        <span>{formatTokens(tokens)}</span>
      )}
      {word ? <span className="agent-conversation-meter-detail font-medium">· {word}</span> : null}
    </>
  );
}

/** As wide as the meter gets. */
const WIDEST: LatestRequest = {
  tokens: 888_800,
  window: 999_900,
  windowFromEarlierRun: false,
  compactedAfter: false,
  tools: null,
};

/** Its widest faces: with each word, and without a window. */
const STAND_INS: [LatestRequest, Level][] = [
  [WIDEST, 'high'],
  [WIDEST, 'nearlyFull'],
  [{ ...WIDEST, window: null }, 'normal'],
];

/**
 * The size of the main agent's latest finished request, on the window its agent reported. Its name
 * and tooltip say that it is a request's size, not what the window holds now, which no agent
 * reports. Its place keeps one width, so the title beside it does not move.
 */
export function ContextMeter({ onOpen }: { onOpen: () => void }) {
  const t = useT();
  const request = useLatestRequest();
  const widest = STAND_INS.map(([request, level], index) => (
    <span key={index} className={FACE}>
      <Face request={request} level={level} />
    </span>
  ));
  return (
    <HeaderSlot shown={request !== null} sizes={widest} className="agent-conversation-meter grid">
      {request ? <MeterButton request={request} onOpen={onOpen} t={t} /> : null}
    </HeaderSlot>
  );
}

/** The request's size and window in words, for the meter's accessible name. */
function sizeName({ tokens, window }: LatestRequest, t: Translator): string {
  if (tokens === null) {
    return window
      ? t('contextMeter.noSizeOfWindow', { window: formatTokens(window) })
      : t('contextMeter.noSize');
  }
  if (!window) return t('contextMeter.size', { tokens: formatTokens(tokens) });
  return t('contextMeter.ofWindow', {
    tokens: formatTokens(tokens),
    window: formatTokens(window),
    share: shareText(tokens, window),
  });
}

/** What the latest request says of the window: its level, all of it in words, and one figure. */
function describe(request: LatestRequest, t: Translator) {
  const { tokens, window } = request;
  const level = levelOf(request);
  const word = levelWord(level, t);
  const size = sizeName(request, t);
  const share = tokens !== null && window ? shareText(tokens, window) : null;
  return {
    level,
    word,
    name: word ? t('contextMeter.withLevel', { size, level: word }) : size,
    short: share ?? (tokens === null ? '–' : formatTokens(tokens)),
  };
}

/** The meter's figure for a phone's sheet; null before a request has finished. */
export function useContextSize() {
  const t = useT();
  const request = useLatestRequest();
  if (!request) return null;
  const { level, name, short } = describe(request, t);
  if (level === 'normal') return { name, short, className: '', mark: null };
  return { name, short, className: LEVEL_CLASS[level], mark: <LevelMark level={level} /> };
}

/** In a phone's bar, the share of the window, once it is high. */
export function ContextWarning() {
  const t = useT();
  const request = useLatestRequest();
  if (!request) return null;
  const { level, name, short } = describe(request, t);
  if (level === 'normal') return null;
  return (
    <span className={`flex shrink-0 items-center gap-1 ${LEVEL_CLASS[level]}`}>
      <LevelMark level={level} />
      <span aria-hidden="true" className="tabular-nums">
        {short}
      </span>
      <span className="sr-only">{name}</span>
    </span>
  );
}

function MeterButton({
  request,
  onOpen,
  t,
}: {
  request: LatestRequest;
  onOpen: () => void;
  t: Translator;
}) {
  const { tokens, windowFromEarlierRun, compactedAfter } = request;
  const { level, word, name } = describe(request, t);
  const hint = [
    t(tokens === null ? 'contextMeter.noSizeHint' : 'contextMeter.hint'),
    ...(windowFromEarlierRun ? [t('contextMeter.earlierWindow')] : []),
    ...(compactedAfter ? [t('contextMeter.compacted')] : []),
    ...(word ? [t('contextMeter.mayCompact')] : []),
  ].join(' ');
  return (
    <Tooltip content={hint}>
      <button
        type="button"
        onClick={onOpen}
        aria-label={name}
        className={`ui-focus-ring ${FACE} ui-press-wide hover:bg-surface-hover ${LEVEL_CLASS[level]}`}
      >
        <Face request={request} level={level} />
      </button>
    </Tooltip>
  );
}
