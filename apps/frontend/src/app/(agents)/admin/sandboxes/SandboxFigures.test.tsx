// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { adminSandbox, adminSandboxUsage } from '@/test/adminSandboxes';

import { summarizeSandboxes, type SandboxObservation } from './present';
import { SandboxFigures } from './SandboxFigures';

vi.mock('./present', async (original) => {
  const actual = await original<typeof import('./present')>();
  return { ...actual, summarizeSandboxes: vi.fn(actual.summarizeSandboxes) };
});

const read = (id: string, age_seconds: number): SandboxObservation => ({
  sandbox: adminSandbox(id, { resource_usage: adminSandboxUsage({ age_seconds }) }),
  observedAtMs: performance.now(),
});
const cpu = () => screen.getByText('CPU in use', { selector: 'dt' }).nextElementSibling;
const later = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers({ toFake: ['Date', 'performance', 'setInterval', 'clearInterval'] });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it('adds the readings up again only when one of them has grown too old', async () => {
  const running = [read('one', 89), read('two', 80)];
  render(<SandboxFigures running={running} />);
  expect(cpu()).toHaveTextContent('0.50 cores');
  vi.mocked(summarizeSandboxes).mockClear();
  await later(1_000);
  expect(summarizeSandboxes).not.toHaveBeenCalled();
  await later(1_000);
  expect(summarizeSandboxes).toHaveBeenCalledTimes(1);
  expect(cpu()).toHaveTextContent('0.25 cores');
  await later(8_000);
  expect(summarizeSandboxes).toHaveBeenCalledTimes(1);
  await later(1_000);
  expect(summarizeSandboxes).toHaveBeenCalledTimes(2);
  expect(cpu()).toHaveTextContent('—');
});

it('does nothing while the page is hidden, and catches up on return', async () => {
  const running = [read('one', 5)];
  render(<SandboxFigures running={running} />);
  const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  act(() => document.dispatchEvent(new Event('visibilitychange')));
  vi.mocked(summarizeSandboxes).mockClear();
  await later(91_000);
  expect(summarizeSandboxes).not.toHaveBeenCalled();
  visibility.mockReturnValue('visible');
  act(() => document.dispatchEvent(new Event('visibilitychange')));
  expect(summarizeSandboxes).toHaveBeenCalledTimes(1);
  expect(cpu()).toHaveTextContent('—');
});

it('shortens a large total, whole on hover, and keeps its unit beside it', () => {
  const many = Array.from({ length: 600 }, (_, index) => read(String(index), 5));
  const view = render(<SandboxFigures running={many} />);
  expect(cpu()).toHaveTextContent(/^150 cores$/);
  view.rerender(<SandboxFigures running={many.slice(0, 51)} />);
  expect(cpu()).toHaveTextContent(/^12\.8 cores$/);
  expect(screen.getByTitle('12.75 cores')).toHaveTextContent('12.8');
});

it('holds the place of each note until the sandboxes are read', () => {
  const view = render(<SandboxFigures running={null} />);
  const notes = () => view.container.querySelectorAll('dd').length;
  expect(screen.getAllByText('—')).toHaveLength(5);
  const before = notes();
  view.rerender(<SandboxFigures running={[read('one', 5)]} />);
  expect(notes()).toBe(before);
});
