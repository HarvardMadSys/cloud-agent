// The conversation's turn directory. The Chat and its rail both read this one derivation, so they
// cannot disagree about which turns exist or which messages belong to each.

import type {
  AgentEvent,
  AgentHistoryTurn,
  AgentJob,
  AttachedFile,
  AgentJobState,
  AgentThreadMessage,
  GoalTurn,
} from '../types';
import { isActiveJobState } from '../conversationJob';
import { goalRows } from '../goal/goalReport';

/**
 * Preview budgets, sized to the rail card's clamps: one prompt line and up to three response
 * lines.
 */
export const PROMPT_PREVIEW_LIMIT = 50;
const RESPONSE_PREVIEW_LIMIT = 120;

export interface ConversationTurnDescription {
  key: string;
  jobId: string;
  displayNo: number;
  messages: AgentThreadMessage[];
  events: AgentEvent[];
  /**
   * Rows from the durable copy, when the stored event log carries no message for this turn (a
   * fork).
   */
  fallbackResponses: AgentThreadMessage[];
  /** The turn's prompt when it is drawn as its own card rather than as one of `messages`. */
  promptCard: string | null;
  attachments?: AttachedFile[];
  /** Absent for a person's turn on a conversation without a goal. */
  goalTurn?: GoalTurn;
  /** Only a stored turn can carry it; the newest turn answers the question elsewhere. */
  forkable: boolean;
  forkUnavailable?: AgentHistoryTurn['forkUnavailable'];
  prompt: string;
  /** Empty while there is no reply to show yet. */
  lastResponse: string;
  state?: AgentJobState;
  isCurrent: boolean;
  /** When a stored turn ran; the newest turn reads its own job instead. */
  startedAt?: string | null;
  finishedAt?: string | null;
}

export interface ConversationTurnNavigationEntry {
  key: string;
  jobId: string;
  displayNo: number;
  /** The round of an automatic goal turn, whose prompt is the platform's. */
  goalRound?: number;
  promptPreview: string;
  responsePreview: string;
  state?: AgentJobState;
  /** Set only when the transcript shows an older attempt than the newest one. */
  previewAttemptNo?: number;
}

interface ConversationTurnOptions {
  /**
   * Display attempt the transcript renders, or 0 for "every attempt"; the preview follows the same
   * filter.
   */
  attemptNo?: number;
  /**
   * A preview is labelled with an attempt only when this proves the shown one is not the newest.
   */
  currentAttemptNo?: number;
}

const GRAPHEME_SEGMENTER =
  typeof Intl === 'undefined' || typeof Intl.Segmenter !== 'function'
    ? null
    : new Intl.Segmenter(undefined, { granularity: 'grapheme' });

const WHITESPACE = /\s/;

/**
 * The text's grapheme clusters, lazily, so a caller with a budget does not pay for the rest.
 * Falling back to code points still avoids splitting a surrogate pair.
 */
function* textCharacters(text: string): Generator<string> {
  if (GRAPHEME_SEGMENTER === null) {
    yield* text;
    return;
  }
  for (const { segment } of GRAPHEME_SEGMENTER.segment(text)) yield segment;
}

function collapseWhitespace(text: string): string {
  return text.replace(/\s+/g, ' ').trim();
}

/**
 * Collapse whitespace and cap at `limit` characters with a trailing ellipsis. Reads only as far as
 * the budget reaches: clustering a whole reply cost tens of milliseconds on every streamed token.
 */
export function previewText(text: string, limit: number): string {
  const budget = Math.max(1, limit);
  if (text.length <= budget) return collapseWhitespace(text);

  let preview = '';
  /** Where the budget's last character ended, for the clipped case. */
  let cut = 0;
  let counted = 0;
  let space = false;
  let clipped = false;

  for (const character of textCharacters(text)) {
    if (WHITESPACE.test(character)) {
      // Leading whitespace is dropped; a run inside becomes one space.
      if (counted > 0) space = true;
      continue;
    }
    if (space) {
      if (counted >= budget) {
        clipped = true;
        break;
      }
      preview += ' ';
      counted += 1;
      space = false;
      if (counted === budget - 1) cut = preview.length;
    }
    if (counted >= budget) {
      clipped = true;
      break;
    }
    preview += character;
    counted += 1;
    if (counted === budget - 1) cut = preview.length;
  }

  // The ellipsis is part of the budget.
  return clipped ? `${preview.slice(0, cut).trimEnd()}…` : preview;
}

function lastEventMessage(events: readonly AgentEvent[]): string {
  const last = events.findLast((event) => event.kind === 'message' && event.text.trim() !== '');
  return last?.kind === 'message' ? last.text : '';
}

function lastAssistantMessage(messages: readonly AgentThreadMessage[]): string {
  return (
    messages.findLast((message) => message.role === 'assistant' && message.content.trim() !== '')
      ?.content ?? ''
  );
}

function visibleForAttempt(event: AgentEvent, attemptNo: number): boolean {
  return event.attemptNo === undefined || attemptNo === 0 || event.attemptNo === attemptNo;
}

// Retained-session bookkeeping belongs to Trajectory: a follow-up in Chat reads as a continuation.
const FOLLOW_UP_INTERNAL_PHASES = new Set([
  'started',
  'init',
  'system',
  'checked_out',
  'workspace_created',
  'workspace_reused',
  'context_restored',
  'setup',
  'workspace_preparing',
  'workspace_ready',
  'workspace_finalizing',
]);

function chatEvents(events: AgentEvent[], turnNo: number): AgentEvent[] {
  if (turnNo <= 1) return events;
  return events.filter(
    (event) => event.kind !== 'lifecycle' || !FOLLOW_UP_INTERNAL_PHASES.has(event.text),
  );
}

/** The turn's prompt, never a message sent into it. */
function firstUserMessage(messages: readonly AgentThreadMessage[]): string {
  return messages.find((message) => message.role === 'user' && !message.midTurn)?.content ?? '';
}

/**
 * The newest turn's stored messages, less its copies of messages sent into it when the log shows
 * those where they arrived. The transcript draws these above the turn's activity.
 */
function storedRowsOf(
  messages: AgentThreadMessage[],
  events: readonly AgentEvent[],
  jobId: string,
): AgentThreadMessage[] {
  if (!events.some((event) => event.kind === 'user_message')) return messages;
  return messages.filter((message) => !(message.midTurn === true && message.jobId === jobId));
}

/**
 * What a turn without replies in its event log shows instead: its durable rows after the prompt,
 * less messages the log already shows where they arrived.
 */
function fallbackRows(
  messages: readonly AgentThreadMessage[],
  events: readonly AgentEvent[],
): AgentThreadMessage[] {
  if (events.some((event) => event.kind === 'message')) return [];
  const shownInline = events.some((event) => event.kind === 'user_message');
  return messages.filter(
    (message) => message.role === 'assistant' || (message.midTurn === true && !shownInline),
  );
}

function historyTurnDescription(turn: AgentHistoryTurn): ConversationTurnDescription {
  const { events, messages, goalTurn } = goalRows({
    events: chatEvents(turn.events, turn.turnNo),
    messages: turn.messages,
    goalTurn: turn.goalTurn,
    state: turn.state,
  });
  const fallbackResponses = fallbackRows(messages, events);
  return {
    key: turn.jobId,
    jobId: turn.jobId,
    displayNo: turn.turnNo,
    state: turn.state,
    ...(goalTurn ? { goalTurn } : {}),
    messages,
    events,
    fallbackResponses,
    promptCard: null,
    ...(turn.attachments ? { attachments: turn.attachments } : {}),
    forkable: turn.forkable,
    ...(turn.forkUnavailable ? { forkUnavailable: turn.forkUnavailable } : {}),
    prompt: firstUserMessage(turn.messages),
    // The previous turn can still be running behind a queued one, and what it has written so far
    // is not its reply.
    lastResponse: isActiveJobState(turn.state)
      ? ''
      : lastEventMessage(events) || lastAssistantMessage(fallbackResponses),
    isCurrent: false,
    startedAt: turn.startedAt,
    finishedAt: turn.finishedAt,
  };
}

/**
 * The stored turns, oldest first. They are immutable, so a page can memoize them while its newest
 * turn streams.
 */
export function describeHistoryTurns(
  job: Pick<AgentJob, 'historyTurns'>,
): ConversationTurnDescription[] {
  return (job.historyTurns ?? []).map(historyTurnDescription);
}

/**
 * The newest turn, which a run may be writing: its preview is held back until the turn settles.
 */
export function describeCurrentTurn(
  job: AgentJob,
  options: ConversationTurnOptions = {},
): ConversationTurnDescription {
  const attemptNo = options.attemptNo ?? 0;
  const recorded = chatEvents(
    job.events.filter((event) => visibleForAttempt(event, attemptNo)),
    job.turnNo,
  );

  // A standalone job carries one flat message list with no turn split, drawn as a single turn.
  const standalone = job.historyTurns === undefined;
  const stored = job.threadMessages ?? [];
  const { events, messages, goalTurn } = goalRows({
    events: recorded,
    messages: storedRowsOf(
      standalone ? stored : stored.filter((message) => message.jobId === job.id),
      recorded,
      job.id,
    ),
    goalTurn: job.goalTurn,
    state: job.state,
  });
  // A forked turn has no event log: its durable copy is the transcript, prompt included.
  const promptCard =
    !standalone && job.historyIncludesPrompt === true ? null : job.prompt || job.title;
  let lastResponse = '';
  if (promptCard === null) {
    lastResponse = lastAssistantMessage(messages) || lastEventMessage(events);
  } else if (!isActiveJobState(job.state)) {
    lastResponse = lastEventMessage(events) || (standalone ? lastAssistantMessage(messages) : '');
  }

  return {
    key: job.id,
    jobId: job.id,
    displayNo: job.turnNo,
    messages,
    events,
    fallbackResponses: fallbackRows(messages, events),
    promptCard,
    ...(job.attachments ? { attachments: job.attachments } : {}),
    forkable: false,
    ...(goalTurn ? { goalTurn } : {}),
    prompt: promptCard ?? firstUserMessage(messages),
    lastResponse,
    state: job.state,
    isCurrent: true,
  };
}

export function describeConversationTurns(
  job: AgentJob,
  options: ConversationTurnOptions = {},
): ConversationTurnDescription[] {
  return [...describeHistoryTurns(job), describeCurrentTurn(job, options)];
}

export function toNavigationEntry(
  turn: ConversationTurnDescription,
  options: ConversationTurnOptions = {},
): ConversationTurnNavigationEntry {
  const attemptNo = options.attemptNo ?? 0;
  const showingOldAttempt =
    turn.isCurrent &&
    attemptNo > 0 &&
    options.currentAttemptNo !== undefined &&
    attemptNo !== options.currentAttemptNo;
  return {
    key: turn.key,
    jobId: turn.jobId,
    displayNo: turn.displayNo,
    ...(turn.goalTurn ? { goalRound: turn.goalTurn.round ?? 1 } : {}),
    promptPreview: previewText(turn.prompt, PROMPT_PREVIEW_LIMIT),
    responsePreview: previewText(turn.lastResponse, RESPONSE_PREVIEW_LIMIT),
    ...(turn.state === undefined ? {} : { state: turn.state }),
    ...(showingOldAttempt ? { previewAttemptNo: attemptNo } : {}),
  };
}

/**
 * Whether two entry lists would render the same marks. The rail draws two elements per turn, and
 * most streamed events change none of them.
 */
export function sameNavigationEntries(
  left: readonly ConversationTurnNavigationEntry[],
  right: readonly ConversationTurnNavigationEntry[],
): boolean {
  return (
    left === right ||
    (left.length === right.length &&
      left.every((one, index) => {
        const other = right[index];
        return (
          one.key === other.key &&
          one.displayNo === other.displayNo &&
          one.goalRound === other.goalRound &&
          one.promptPreview === other.promptPreview &&
          one.responsePreview === other.responsePreview &&
          one.state === other.state &&
          one.previewAttemptNo === other.previewAttemptNo
        );
      }))
  );
}

export function messageBlockKey(jobId: string, messageId: number): string {
  return `${jobId}:m${messageId}`;
}

/** The stored event id when the row has one, which folding a tool result into its call keeps. */
export function eventBlockKey(jobId: string, event: AgentEvent, index: number): string {
  if (event.kind === 'tool_use' && event.activityKey)
    return `${jobId}:activity:${event.activityKey}`;
  return `${jobId}:e${event.sourceEventId ?? `i${index}`}`;
}
