// Project recorded Codex item identities and recognize runtime-only notices.
// Callers must retain the original records for Raw/export.
import type { StoredEvent } from './trajectorySteps';

export function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function rawRecord(event: StoredEvent): Record<string, unknown> | null {
  if (event.event_type !== 'raw') return null;
  const payload = record(event.payload);
  let value = record(payload.notification);
  if (payload.protocol !== 'codex-app-server' || !value.method) {
    const text = payload.line ?? payload.text;
    if (typeof text !== 'string') return null;
    try {
      value = record(JSON.parse(text));
    } catch {
      return null;
    }
  }
  return value;
}

export function rawNotification(event: StoredEvent): Record<string, unknown> | null {
  const value = rawRecord(event);
  return value && typeof value.method === 'string' && value.method && value.id === undefined
    ? value
    : null;
}

/** Claude retains its first counter as a raw diagnostic, including in old runs. */
export function isRuntimeTelemetry(event: StoredEvent): boolean {
  const value = rawRecord(event);
  if (value?.type !== 'system' || value.subtype !== 'thinking_tokens') return false;
  // An explicit failure must remain visible even on an otherwise known counter.
  return ![record(event.payload), value].some(
    (payload) =>
      Boolean(payload.error) ||
      payload.is_error === true ||
      payload.status === 'failed' ||
      payload.status === 'error',
  );
}

export function notificationHasError(notification: Record<string, unknown>): boolean {
  const params = record(notification.params);
  const item = record(params.item);
  const status = record(params.status).type ?? params.status ?? item.status;
  return Boolean(
    notification.method === 'error' ||
    notification.error ||
    params.error ||
    item.error ||
    params.is_error === true ||
    status === 'failed' ||
    status === 'error',
  );
}

const PROGRESS_METHODS = new Set([
  'thread/started',
  'thread/status/changed',
  'thread/tokenUsage/updated',
  'turn/started',
  'remoteControl/status/changed',
  'account/rateLimits/updated',
  'item/agentMessage/delta',
  'item/reasoning/summaryTextDelta',
  'item/reasoning/summaryPartAdded',
  'item/reasoning/textDelta',
  'item/commandExecution/outputDelta',
  'item/mcpToolCall/progress',
]);

const COLLAB_TOOL_NAMES: Record<string, string> = {
  spawnAgent: 'spawn_agent',
  sendInput: 'send_input',
  resumeAgent: 'resume_agent',
  wait: 'wait',
  closeAgent: 'close_agent',
  sendMessage: 'send_message',
  followupTask: 'followup_task',
  interruptAgent: 'interrupt_agent',
  listAgents: 'list_agents',
};

export function isRuntimeNotification(notification: Record<string, unknown>): boolean {
  if (notificationHasError(notification)) return false;
  const item = record(record(notification.params).item);
  if (PROGRESS_METHODS.has(String(notification.method))) return true;
  return (
    (notification.method === 'item/started' || notification.method === 'item/updated') &&
    (['agentMessage', 'reasoning', 'commandExecution', 'mcpToolCall'].includes(String(item.type)) ||
      (item.type === 'collabAgentToolCall' &&
        typeof item.id === 'string' &&
        !!item.id &&
        typeof item.tool === 'string' &&
        Object.prototype.hasOwnProperty.call(COLLAB_TOOL_NAMES, item.tool)))
  );
}

/** A piece of an answer, reported while the model was still writing it. */
interface ReplyPreviewPiece {
  previewId: string;
  text: string;
  /** The text replaces what was shown so far instead of extending it. */
  reset: boolean;
}

/**
 * Read a stored answer preview. Every harness's host batches the answer text
 * into these `raw` records; the complete `message` with the same `preview_id`
 * replaces them.
 */
export function replyPreviewPiece(event: StoredEvent): ReplyPreviewPiece | null {
  if (event.event_type !== 'raw') return null;
  const payload = record(event.payload);
  if (
    payload.protocol !== 'reply-preview' ||
    typeof payload.preview_id !== 'string' ||
    typeof payload.delta !== 'string'
  ) {
    return null;
  }
  return { previewId: payload.preview_id, text: payload.delta, reset: payload.reset === true };
}

function scope(event: StoredEvent, id: string): string {
  return `${'job_id' in event ? event.job_id : ''}:${event.attempt_id}:${id}`;
}

function collabResult(item: Record<string, unknown>): string {
  return JSON.stringify({
    status: item.status,
    receiverThreadIds: item.receiverThreadIds,
    agentsStates: item.agentsStates,
  });
}

/** What a log's events say about the whole log, kept while its events are projected. */
interface ProjectionState {
  /** Native items some record names, which makes their notifications readable. */
  identified: Set<string>;
  /** Items an event was projected without, because no record had named them yet. */
  unidentified: Set<string>;
  /** Each collaboration call's arguments, merged from every snapshot of it. */
  collabSnapshots: Map<string, Record<string, unknown>>;
  /** Calls already given their merged arguments. */
  collabInputs: Set<string>;
  /** Calls whose first start has been projected. */
  collabCalls: Set<string>;
}

/**
 * Projects one log's events in order, without projecting the earlier ones
 * again for each event appended.
 *
 * A later event can change how an earlier one reads in two ways: a record
 * naming a native item makes that item's notifications readable, and a
 * collaboration snapshot completes the arguments of the call it belongs to.
 * `observe` reads a batch for both before its events are projected, and
 * returns false when the batch changes an event already projected; the caller
 * then projects the whole log again.
 */
export interface ProtocolProjection {
  observe(events: readonly StoredEvent[]): boolean;
  project(event: StoredEvent): StoredEvent;
}

export function createProtocolProjection(): ProtocolProjection {
  const state: ProjectionState = {
    identified: new Set(),
    unidentified: new Set(),
    collabSnapshots: new Map(),
    collabInputs: new Set(),
    collabCalls: new Set(),
  };
  return {
    observe: (events) => observeLog(state, events),
    project: (event) => projectEvent(state, event),
  };
}

function observeLog(state: ProjectionState, events: readonly StoredEvent[]): boolean {
  let consistent = true;
  for (const event of events) {
    const nativeId = record(event.payload).native_item_id;
    if (typeof nativeId === 'string') {
      const key = scope(event, nativeId);
      if (state.unidentified.has(key)) consistent = false;
      state.identified.add(key);
    }
    const notification = rawNotification(event);
    const item = record(record(notification?.params).item);
    if (
      item.type === 'collabAgentToolCall' &&
      typeof item.id === 'string' &&
      item.id &&
      ['item/started', 'item/updated', 'item/completed'].includes(String(notification?.method))
    ) {
      const key = scope(event, item.id);
      if (state.collabInputs.has(key)) consistent = false;
      state.collabSnapshots.set(key, { ...state.collabSnapshots.get(key), ...item });
    }
  }
  return consistent;
}

/** Old normalized replies omitted item IDs. Do not guess their stream owner. */
export function projectProtocolEvents(events: StoredEvent[]): StoredEvent[] {
  const projection = createProtocolProjection();
  projection.observe(events);
  return events.map((event) => projection.project(event));
}

function projectEvent(state: ProjectionState, event: StoredEvent): StoredEvent {
  const piece = replyPreviewPiece(event);
  if (piece) {
    return {
      ...event,
      event_type: 'message',
      payload: {
        text: piece.text,
        preview_id: piece.previewId,
        stream_state: piece.reset ? 'reset' : 'delta',
      },
    };
  }
  const notification = rawNotification(event);
  if (!notification) return event;
  return (
    planUpdate(event, notification) ??
    collabCall(state, event, notification) ??
    itemNotification(state, event, notification)
  );
}

function planUpdate(event: StoredEvent, notification: Record<string, unknown>): StoredEvent | null {
  const params = record(notification.params);
  if (
    notification.method !== 'turn/plan/updated' ||
    notificationHasError(notification) ||
    typeof params.turnId !== 'string' ||
    !params.turnId ||
    !Array.isArray(params.plan) ||
    !params.plan.every((entry) => {
      const step = record(entry);
      return (
        typeof step.step === 'string' &&
        ['pending', 'inProgress', 'completed'].includes(String(step.status))
      );
    })
  ) {
    return null;
  }
  return {
    ...event,
    event_type: 'tool_use',
    payload: {
      ...record(event.payload),
      id: `codex-plan:${params.turnId}:${event.id}`,
      name: 'update_plan',
      input: {
        explanation: params.explanation,
        plan: params.plan.map((entry) => {
          const step = record(entry);
          return {
            step: step.step,
            status: step.status === 'inProgress' ? 'in_progress' : step.status,
          };
        }),
      },
      native_tool_request: true,
      // The notification records a committed plan update; it is not an
      // invocation awaiting a later result or a completed work plan.
      native_tool_status: 'completed',
    },
  };
}

/** Whether a notification is a start, update or completion of a known collaboration call. */
function isCollabCall(
  item: Record<string, unknown>,
  method: unknown,
): item is { id: string; tool: string } {
  return (
    item.type === 'collabAgentToolCall' &&
    typeof item.id === 'string' &&
    !!item.id &&
    typeof item.tool === 'string' &&
    Object.prototype.hasOwnProperty.call(COLLAB_TOOL_NAMES, item.tool) &&
    (method === 'item/started' || method === 'item/updated' || method === 'item/completed')
  );
}

/** A collaboration call's start, completion or repeated snapshot; null for any other record. */
function collabCall(
  state: ProjectionState,
  event: StoredEvent,
  notification: Record<string, unknown>,
): StoredEvent | null {
  const item = record(record(notification.params).item);
  if (!isCollabCall(item, notification.method)) return null;
  // Native update snapshots repeat a call identity. Only its first recorded
  // start becomes a call; later snapshots remain inspectable runtime records.
  // A retry may reuse that identity, so deduplication has the same job/attempt
  // scope as tool-result pairing.
  const key = scope(event, item.id);
  if (notification.method === 'item/completed') {
    return collabCompletion(state.collabCalls.has(key), event, notification, item);
  }
  if (notificationHasError(notification) || state.collabCalls.has(key)) return event;
  state.collabCalls.add(key);
  state.collabInputs.add(key);
  return {
    ...event,
    event_type: 'tool_use',
    payload: {
      ...record(event.payload),
      id: item.id,
      name: COLLAB_TOOL_NAMES[item.tool],
      input: state.collabSnapshots.get(key) ?? item,
      native_tool_request: true,
    },
  };
}

function collabCompletion(
  started: boolean,
  event: StoredEvent,
  notification: Record<string, unknown>,
  item: Record<string, unknown> & { id: string; tool: string },
): StoredEvent {
  const payload = record(event.payload);
  if (!started) {
    // Backfilled history can begin with a completion. That snapshot
    // records the call's arguments and outcome; show those without
    // inventing a start event or an execution interval.
    return {
      ...event,
      event_type: 'tool_use',
      payload: {
        ...payload,
        id: item.id,
        name: COLLAB_TOOL_NAMES[item.tool],
        input: item,
        output: collabResult(item),
        is_error: notificationHasError(notification),
        native_tool_request: true,
        native_tool_completion_only: true,
        native_tool_status: notificationHasError(notification)
          ? 'failed'
          : item.status === 'interrupted'
            ? 'cancelled'
            : 'completed',
      },
    };
  }
  return {
    ...event,
    event_type: 'tool_result',
    payload: {
      ...payload,
      tool_use_id: item.id,
      is_error: notificationHasError(notification),
      content: collabResult(item),
      ...(item.status === 'interrupted' ? { native_tool_status: 'cancelled' } : {}),
    },
  };
}

/** Whether a record names this item, remembering an item that none has named yet. */
function isIdentified(state: ProjectionState, event: StoredEvent, id: string): boolean {
  const key = scope(event, id);
  if (state.identified.has(key)) return true;
  state.unidentified.add(key);
  return false;
}

function itemNotification(
  state: ProjectionState,
  event: StoredEvent,
  notification: Record<string, unknown>,
): StoredEvent {
  if (notificationHasError(notification)) return event;
  const payload = record(event.payload);
  const params = record(notification.params);
  const item = record(params.item);
  const method = notification.method;
  const id =
    typeof item.id === 'string' ? item.id : typeof params.itemId === 'string' ? params.itemId : '';
  if (!id) return event;
  // A user message's snapshots are never output deltas, so this needs no
  // check of the item first.
  if (method === 'item/commandExecution/outputDelta' && typeof params.delta === 'string') {
    return {
      ...event,
      event_type: 'tool_output',
      payload: { ...payload, tool_use_id: id, text: params.delta },
    };
  }
  const read =
    item.type === 'userMessage' &&
    ['item/started', 'item/updated', 'item/completed'].includes(String(method))
      ? userInput(item)
      : payload.protocol === 'codex-app-server' || isIdentified(state, event, id)
        ? streamedText(method, item, params)
        : null;
  if (!read) return event;
  return {
    ...event,
    event_type: read.type,
    payload: {
      ...payload,
      text: read.text,
      native_item_id: id,
      stream_state: read.state,
      // Reasoning summary and full text are separate native content channels.
      stream_channel: method === 'item/reasoning/textDelta' ? 'reasoning' : 'summary',
    },
  };
}

interface ItemRead {
  type: string;
  text: string;
  state: string;
}

function userInput(item: Record<string, unknown>): ItemRead {
  const content = Array.isArray(item.content) ? item.content : [];
  return {
    type: 'input',
    text: content
      .map((block) => {
        const value = record(block);
        return value.type === 'text' && typeof value.text === 'string' ? value.text : '';
      })
      .filter(Boolean)
      .join('\n'),
    state: 'snapshot',
  };
}

function streamedText(
  method: unknown,
  item: Record<string, unknown>,
  params: Record<string, unknown>,
): ItemRead | null {
  if (
    (method === 'item/started' || method === 'item/updated') &&
    ['agentMessage', 'reasoning'].includes(String(item.type))
  ) {
    return {
      type: item.type === 'reasoning' ? 'thinking' : 'message',
      text: typeof item.text === 'string' ? item.text : '',
      state: method === 'item/started' ? 'started' : 'snapshot',
    };
  }
  if (method === 'item/agentMessage/delta' && typeof params.delta === 'string') {
    return { type: 'message', text: params.delta, state: 'delta' };
  }
  if (
    ['item/reasoning/summaryTextDelta', 'item/reasoning/textDelta'].includes(String(method)) &&
    typeof params.delta === 'string'
  ) {
    return { type: 'thinking', text: params.delta, state: 'delta' };
  }
  return null;
}
