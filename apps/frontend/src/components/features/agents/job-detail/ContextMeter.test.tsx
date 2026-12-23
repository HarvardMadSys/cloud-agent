// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import type { StoredEvent } from '../trajectory/trajectorySteps';
import { ContextMeter } from './ContextMeter';
import { LatestRequestProvider } from './latestRequestContext';

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, 'en'));
afterEach(cleanup);

/** A Codex request of `tokens`, with the window it reported. */
function request(id: number, tokens: number, window: number | null = 200_000): StoredEvent {
  return {
    id,
    seq: id,
    attempt_id: 1,
    event_type: 'raw',
    created_at: null,
    payload: {
      protocol: 'codex-app-server',
      notification: {
        method: 'thread/tokenUsage/updated',
        params: {
          tokenUsage: { last: { inputTokens: tokens }, modelContextWindow: window },
        },
      },
    },
  };
}

function meter(
  events: StoredEvent[],
  { loading = false, failed = false, onOpen = vi.fn(), thread = 'a' } = {},
) {
  return (
    <LocaleProvider>
      <LatestRequestProvider threadId={thread} events={events} loading={loading} failed={failed}>
        <ContextMeter onOpen={onOpen} />
      </LatestRequestProvider>
    </LocaleProvider>
  );
}

it('shows the latest request on its reported window, and opens Context', () => {
  const onOpen = vi.fn();
  render(meter([request(1, 9_000), request(2, 38_800)], { onOpen }));
  const button = screen.getByRole('button', {
    name: 'Latest request: 38.8K of a 200K token window, 19%',
  });
  expect(button).toHaveTextContent('38.8K/ 200K·19%');
  expect(button).toHaveAccessibleDescription(/as reported, not what the window holds now/);
  fireEvent.click(button);
  expect(onOpen).toHaveBeenCalledOnce();
});

it('shows a Codex call the host counted at its own size, its cache counted once', () => {
  const payload = {
    input_tokens: 38_800,
    cache_read_tokens: 36_000,
    cache_write_tokens: 0,
    output_tokens: 5,
    context_window: 200_000,
    usage_id: 'codex:main:38805',
  };
  render(meter([{ ...request(1, 0), event_type: 'usage', payload }]));
  expect(
    screen.getByRole('button', {
      name: 'Latest request: 38.8K of a 200K token window, 19%',
    }),
  ).toBeInTheDocument();
});

it('shows the size alone when no window was reported', () => {
  render(meter([request(1, 38_800, null)]));
  const button = screen.getByRole('button', { name: 'Latest request: 38.8K tokens' });
  expect(button).toHaveTextContent(/^38\.8K$/);
});

it.each([
  [139_000, '70%', null, 'text-muted'],
  [140_000, '70%', 'High', 'text-status-warning'],
  [179_000, '90%', 'High', 'text-status-warning'],
  [180_000, '90%', 'Nearly full', 'text-status-error'],
])('at %i of 200K says %s and %s', (tokens, share, word, className) => {
  render(meter([request(1, tokens)]));
  const button = screen.getByRole('button', { name: new RegExp(share) });
  expect(button).toHaveClass(className);
  if (word) {
    expect(button).toHaveAccessibleName(new RegExp(`${word}$`));
    expect(button).toHaveTextContent(word);
    const mark = word === 'High' ? 'high' : 'nearlyFull';
    expect(button.querySelector('svg')).toHaveAttribute('data-level', mark);
    expect(button).toHaveAccessibleDescription(/may compact the conversation/);
  } else expect(button).not.toHaveTextContent(/High|full/);
});

it('stops warning once the agent compacted the conversation, and says that it did', () => {
  const compacted: StoredEvent = {
    ...request(2, 0),
    payload: {
      protocol: 'codex-app-server',
      notification: { method: 'thread/compacted', params: {} },
    },
  };
  render(meter([request(1, 190_000), compacted]));
  const button = screen.getByRole('button', { name: /95%$/ });
  expect(button).toHaveClass('text-muted');
  expect(button).toHaveAccessibleDescription(/has compacted the conversation since/);
});

it('says when the size was not reported, with the window that was', () => {
  const { rerender } = render(meter([request(1, 190_000), request(2, 0)]));
  const button = screen.getByRole('button', {
    name: 'Latest request: size not reported, in a 200K token window',
  });
  expect(button).toHaveTextContent('Not reported—/ 200K');
  expect(button).not.toHaveTextContent(/\b0\b|%/);
  expect(button).toHaveClass('text-muted');
  expect(button).toHaveAccessibleDescription(/did not report how large the input/);
  rerender(meter([request(1, 0, null)]));
  expect(screen.getByRole('button', { name: 'Latest request: size not reported' })).toBeVisible();
});

it('shows nothing while nothing is recorded', () => {
  render(meter([]));
  expect(screen.queryByRole('button')).toBeNull();
});

it('waits for the whole history, then keeps its number through a later read', () => {
  const { rerender } = render(meter([request(1, 9_000)], { loading: true }));
  expect(screen.queryByRole('button')).toBeNull();
  const all = [request(1, 9_000), request(2, 38_800)];
  rerender(meter(all));
  rerender(meter(all, { loading: true }));
  expect(screen.getByRole('button', { name: /38\.8K/ })).toBeInTheDocument();
  rerender(meter([request(3, 50_000)], { loading: true, thread: 'b' }));
  expect(screen.queryByRole('button')).toBeNull();
});

it('shows nothing from the first pages of a history whose read failed', () => {
  const { rerender } = render(meter([request(1, 9_000)], { failed: true }));
  expect(screen.queryByRole('button')).toBeNull();
  const all = [request(1, 9_000), request(2, 38_800)];
  rerender(meter(all));
  rerender(meter(all, { failed: true }));
  expect(screen.getByRole('button', { name: /38\.8K/ })).toBeInTheDocument();
});

it('says when an earlier run reported the window', () => {
  const run = (id: number, rest: Partial<StoredEvent>, job_id: string) =>
    ({ ...request(id, 0), attempt_id: id > 1 ? 2 : 1, job_id, ...rest }) as StoredEvent;
  const events = [
    run(
      1,
      { event_type: 'lifecycle', payload: { phase: 'result', context_windows: { m: 200_000 } } },
      'a',
    ),
    run(2, { event_type: 'usage', payload: { input_tokens: 38_800 } }, 'b'),
  ];
  const jobs = ['a', 'b'].map((id) => ({ id, runtime: 'pi', model: 'm' }));
  render(
    <LocaleProvider>
      <LatestRequestProvider threadId="a" events={events} jobs={jobs} loading={false}>
        <ContextMeter onOpen={vi.fn()} />
      </LatestRequestProvider>
    </LocaleProvider>,
  );
  expect(
    screen.getByRole('button', { name: /200K token window, 19%/ }),
  ).toHaveAccessibleDescription(/window was reported by an earlier run on the same model/);
});

it('speaks Chinese', () => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  render(meter([request(1, 190_000)]));
  expect(
    screen.getByRole('button', {
      name: '最近的请求：200K token 的窗口中用了 190K，95%。快满了',
    }),
  ).toBeInTheDocument();
});
