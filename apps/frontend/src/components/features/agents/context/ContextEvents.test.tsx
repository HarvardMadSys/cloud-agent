// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { ThreadContextApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { contextEvent, contextPoint, threadContext } from '@/test/threadContext';
import { ContextEvents } from './ContextEvents';
import { compactionRequest, eventSourceKey, supportReasonKey } from './contextEventsPresent';

// Chinese loads on demand, and these tests read it synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

function rowsOf(): HTMLElement[] {
  return within(screen.getByRole('list', { name: 'Context events' })).getAllByRole('listitem');
}

/** The first attempt of run 1 failed; the second went on. */
const EVENTS = [
  contextEvent({ span_id: '1:1', superseded: true }),
  contextEvent({ span_id: '2:1', items: 2, chars: 120, tokens: 30 }),
  contextEvent({
    kind: 'compaction',
    source: 'cli_compact_boundary',
    label: 'auto',
    span_id: '2:5',
    before_tokens: 90_000,
    after_tokens: 9_000,
    tokens: -81_000,
  }),
  contextEvent({ kind: 'compaction', source: 'codex_context_compaction', span_id: '2:6' }),
  contextEvent({
    kind: 'model_switch',
    source: 'turn_settings',
    turn_no: 2,
    span_id: null,
    from_value: 'm1',
    to_value: 'm2',
  }),
  contextEvent({
    kind: 'mode',
    source: 'claude_plan_tool',
    turn_no: 2,
    span_id: '3:3',
    to_value: 'plan_entered',
  }),
];

function view(): ThreadContextApi {
  return threadContext({
    events: EVENTS,
    events_omitted: 3,
    event_capabilities: [
      {
        runtime: 'claude-code',
        kind: 'prune',
        support: 'not_reported',
        reason: 'claude_microcompact_unrecorded',
      },
      { runtime: 'claude-code', kind: 'compaction', support: 'reported', reason: null },
    ],
  });
}

it('lists every kind with its count and filters to one kind', () => {
  render(
    <ContextEvents
      view={view()}
      nowMs={Date.parse('2026-10-29T12:00:00Z')}
      onOpenPoint={vi.fn()}
      onSelect={vi.fn()}
    />,
  );
  const filters = screen.getByRole('group', { name: 'Show events of one kind' });
  expect(within(filters).getByRole('button', { name: /All 5/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  expect(within(filters).getByRole('button', { name: /Prunes 0/ })).toBeInTheDocument();
  expect(rowsOf()).toHaveLength(EVENTS.length);

  fireEvent.click(within(filters).getByRole('button', { name: /Compactions 2/ }));
  const rows = rowsOf();
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent('Trigger: Automatic');
  expect(rows[0]).toHaveTextContent('The CLI reported 90K → 9K tokens');
  expect(rows[1]).toHaveTextContent('Trigger not reported');
  // A compaction whose CLI gave no sizes says so; no size is made up.
  expect(rows[1]).toHaveTextContent('The CLI reported no sizes.');

  fireEvent.click(within(filters).getByRole('button', { name: /Prunes 0/ }));
  expect(screen.getByText('None of this kind are recorded.')).toBeInTheDocument();
  expect(screen.getByText('3 more events are counted but not listed.')).toBeInTheDocument();
});

it('marks estimates, retried attempts, and changes, and opens the step or turn', () => {
  const onOpenPoint = vi.fn();
  render(
    <ContextEvents
      view={view()}
      nowMs={Date.parse('2026-10-29T12:00:00Z')}
      onOpenPoint={onOpenPoint}
      onSelect={vi.fn()}
    />,
  );
  const [retried, injection, , , modelSwitch, mode] = rowsOf();
  expect(injection).toHaveTextContent('Platform: memory');
  expect(injection).toHaveTextContent('30 tokens, estimated from 120 characters');
  expect(retried).toHaveTextContent('From an attempt that was retried; not counted.');
  // An injection whose size the platform cannot see is not given one.
  expect(retried).toHaveTextContent('Its size is not visible to the platform');
  expect(modelSwitch).toHaveTextContent('m1 → m2');
  expect(mode).toHaveTextContent('Entered plan mode');
  expect(mode).not.toHaveTextContent('Now');

  // The Trajectory has no step for what the platform added: it opens the turn.
  fireEvent.click(within(injection).getByRole('button', { name: 'Open run' }));
  expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j1', turnNo: 1, spanId: null });
  fireEvent.click(within(mode).getByRole('button', { name: 'Open step' }));
  expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j2', turnNo: 2, spanId: '3:3' });
  fireEvent.click(within(modelSwitch).getByRole('button', { name: 'Open run' }));
  expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j2', turnNo: 2, spanId: null });
});

it('says why a runtime cannot show a kind of event', () => {
  render(<ContextEvents view={view()} nowMs={0} onOpenPoint={vi.fn()} onSelect={vi.fn()} />);
  fireEvent.click(screen.getByText('What each agent can show'));
  expect(
    screen.getByText(
      /Claude Code clears old tool results inside the CLI and writes no record of it/,
    ),
  ).toBeInTheDocument();
  expect(screen.queryByText(/claude-code · Compactions/)).not.toBeInTheDocument();
});

it('names known producers and reasons, and falls back for unknown ones', () => {
  expect(eventSourceKey('platform_goal')).toBe('context.events.source.platform_goal');
  expect(eventSourceKey('something_new')).toBeNull();
  expect(supportReasonKey('opencode_prune_off')).toBe('context.events.reason.opencode_prune_off');
  expect(supportReasonKey('nonsense')).toBe('context.events.reason.unknown_runtime');
});

// The last of run 1's requests follows a compaction.
const REQUESTS = [0, 1, 2, 3].map((index) =>
  contextPoint(index, { after_compaction: index === 3 }),
);

const COMPACTION = contextEvent({
  kind: 'compaction',
  source: 'cli_compact_boundary',
  label: 'manual',
  span_id: '1:6',
  before_tokens: 90_000,
  observed_before: 91_000,
  observed_after: 12_000,
  next_request: 3,
});

describe('compactions in the events', () => {
  it('are shown on the trend at the request after them, or at the last one so far', () => {
    expect(compactionRequest(REQUESTS, { next_request: 3, turn_no: 1 })).toBe(REQUESTS[3]);
    const later = [...REQUESTS, contextPoint(4, { turn_no: 2 })];
    expect(compactionRequest(later, { next_request: null, turn_no: 1 })).toBe(REQUESTS[3]);
    expect(compactionRequest([], { next_request: null, turn_no: 1 })).toBeNull();
  });

  it('say both the CLI’s sizes and the requests’ own, and select their request', () => {
    const onSelect = vi.fn();
    const onOpenPoint = vi.fn();
    const unsized = contextEvent({
      ...COMPACTION,
      span_id: '1:9',
      label: null,
      before_tokens: null,
      observed_after: null,
      next_request: null,
    });
    render(
      <ContextEvents
        view={threadContext({ requests: REQUESTS, events: [COMPACTION, unsized] })}
        nowMs={0}
        onOpenPoint={onOpenPoint}
        onSelect={onSelect}
      />,
    );
    const [manual, unknown] = rowsOf();
    expect(manual).toHaveTextContent('Trigger: Manual');
    expect(manual).toHaveTextContent('The CLI reported 90K tokens before');
    expect(manual).toHaveTextContent('Requests observed around it: 91K → 12K');
    expect(unknown).toHaveTextContent('Trigger not reported');
    expect(unknown).toHaveTextContent('The CLI reported no sizes.');
    expect(unknown).toHaveTextContent('Requests observed around it: 91K → —');

    fireEvent.click(within(manual).getByRole('button', { name: 'Show in trend' }));
    expect(onSelect).toHaveBeenLastCalledWith(3);
    fireEvent.click(within(manual).getByRole('button', { name: 'Open step' }));
    expect(onOpenPoint).toHaveBeenLastCalledWith({ jobId: 'j1', turnNo: 1, spanId: '1:6' });
  });

  it('are named in Chinese', () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <ContextEvents
          view={threadContext({ requests: REQUESTS, events: [COMPACTION] })}
          nowMs={0}
          onOpenPoint={vi.fn()}
          onSelect={vi.fn()}
        />
      </LocaleProvider>,
    );
    expect(screen.getByRole('heading', { name: '上下文事件' })).toBeInTheDocument();
    const list = screen.getByRole('list', { name: '上下文事件' });
    const row = within(list).getByRole('listitem');
    expect(row).toHaveTextContent('91K → 12K');
    expect(row).toHaveTextContent('触发方式：手动');
    expect(within(row).getByRole('button', { name: '在趋势中查看' })).toBeInTheDocument();
  });
});
