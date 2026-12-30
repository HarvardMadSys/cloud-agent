// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { attemptLog, happened, told } from '@/test/trajectories';
import { ContextMeter } from './ContextMeter';
import { LatestRequestProvider } from './latestRequestContext';

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => localStorage.setItem(LOCALE_STORAGE_KEY, 'en'));
afterEach(cleanup);

type Told = ReturnType<typeof told>;

/** An answer to a request of `tokens`, with the window it reported. */
const request = (tokens: number | null, window: number | null = 200_000) =>
  told('answer', {
    facts: { prompt_tokens: tokens ?? undefined, context_window: window ?? undefined },
  });

function meter(
  spans: Told[],
  { loading = false, failed = false, onOpen = vi.fn(), thread = 'a' } = {},
) {
  const trajectory = withRead(NO_TRAJECTORY, [attemptLog(spans)]);
  return (
    <LocaleProvider>
      <LatestRequestProvider key={thread} {...{ trajectory, loading, failed }}>
        <ContextMeter onOpen={onOpen} />
      </LatestRequestProvider>
    </LocaleProvider>
  );
}

it('shows the latest request on its reported window, and opens Context', () => {
  const onOpen = vi.fn();
  render(meter([request(9_000), request(38_800)], { onOpen }));
  const button = screen.getByRole('button', {
    name: 'Latest request: 38.8K of a 200K token window, 19%',
  });
  expect(button).toHaveTextContent('38.8K/ 200K·19%');
  expect(button).toHaveAccessibleDescription(/as reported, not what the window holds now/);
  fireEvent.click(button);
  expect(onOpen).toHaveBeenCalledOnce();
});

it('shows the size alone when no window was reported', () => {
  render(meter([request(38_800, null)]));
  const button = screen.getByRole('button', { name: 'Latest request: 38.8K tokens' });
  expect(button).toHaveTextContent(/^38\.8K$/);
});

it.each([
  [139_000, '70%', null, 'text-muted'],
  [140_000, '70%', 'High', 'text-status-warning'],
  [179_000, '90%', 'High', 'text-status-warning'],
  [180_000, '90%', 'Nearly full', 'text-status-error'],
])('at %i of 200K says %s and %s', (tokens, share, word, className) => {
  render(meter([request(tokens)]));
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
  render(meter([request(190_000), happened('compaction_start')]));
  const button = screen.getByRole('button', { name: /95%$/ });
  expect(button).toHaveClass('text-muted');
  expect(button).toHaveAccessibleDescription(/has compacted the conversation since/);
});

it('says when the size was not reported, with the window that was', () => {
  const { rerender } = render(meter([request(null), request(null)]));
  const button = screen.getByRole('button', {
    name: 'Latest request: size not reported, in a 200K token window',
  });
  expect(button).toHaveTextContent('Not reported—/ 200K');
  expect(button).not.toHaveTextContent(/\b0\b|%/);
  expect(button).toHaveClass('text-muted');
  expect(button).toHaveAccessibleDescription(/did not report how large the input/);
  rerender(meter([request(null, null)]));
  expect(screen.getByRole('button', { name: 'Latest request: size not reported' })).toBeVisible();
});

it('shows nothing while nothing is recorded', () => {
  render(meter([]));
  expect(screen.queryByRole('button')).toBeNull();
});

it('waits for the whole history, then keeps its number through a later read', () => {
  const { rerender } = render(meter([request(9_000)], { loading: true }));
  expect(screen.queryByRole('button')).toBeNull();
  const all = [request(9_000), request(38_800)];
  rerender(meter(all));
  rerender(meter(all, { loading: true }));
  expect(screen.getByRole('button', { name: /38\.8K/ })).toBeInTheDocument();
  rerender(meter([request(50_000)], { loading: true, thread: 'b' }));
  expect(screen.queryByRole('button')).toBeNull();
});

it('shows nothing from the first pages of a history whose read failed', () => {
  const { rerender } = render(meter([request(9_000)], { failed: true }));
  expect(screen.queryByRole('button')).toBeNull();
  const all = [request(9_000), request(38_800)];
  rerender(meter(all));
  rerender(meter(all, { failed: true }));
  expect(screen.getByRole('button', { name: /38\.8K/ })).toBeInTheDocument();
});

it('says when an earlier run reported the window', () => {
  const windowed = told('attempt', { facts: { context_window: 200_000 } });
  const trajectory = withRead(NO_TRAJECTORY, [
    attemptLog([windowed], { attempt_id: 1, job_id: 'a' }),
    attemptLog([request(38_800, null)], { attempt_id: 2, job_id: 'b' }),
  ]);
  const jobs = ['a', 'b'].map((id) => ({ id, runtime: 'pi', model: 'm' }));
  render(
    <LocaleProvider>
      <LatestRequestProvider trajectory={trajectory} jobs={jobs} loading={false}>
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
  render(meter([request(190_000)]));
  expect(
    screen.getByRole('button', {
      name: '最近的请求：200K token 的窗口中用了 190K，95%。快满了',
    }),
  ).toBeInTheDocument();
});
