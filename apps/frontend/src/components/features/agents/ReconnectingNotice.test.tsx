// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { QUIET_MS, readAnswered, readFailed } from '@/lib/api/serverReach';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';

import { ReconnectingNotice } from './ReconnectingNotice';

const unanswered = () => new APIError('SERVICE_UNAVAILABLE', 'HTTP 503', 503);

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it('says nothing during the quiet seconds, then that it is reconnecting, in a region that takes no room', () => {
  render(<ReconnectingNotice />);
  const region = screen.getByRole('status');
  expect(region).toHaveClass('h-0');
  expect(region).toBeEmptyDOMElement();

  act(() => {
    readFailed(unanswered());
    vi.advanceTimersByTime(QUIET_MS - 1);
  });
  expect(region).toBeEmptyDOMElement();
  act(() => {
    vi.advanceTimersByTime(1);
  });
  expect(region).toHaveTextContent('Reconnecting…');

  act(() => readAnswered());
  expect(screen.getByRole('status')).toBe(region);
  expect(region).toBeEmptyDOMElement();
});

it('speaks the reader’s language', async () => {
  vi.useRealTimers();
  await loadDictionary('zh-CN');
  localStorage.setItem('agents.locale', 'zh-CN');
  vi.useFakeTimers();
  render(
    <LocaleProvider>
      <ReconnectingNotice />
    </LocaleProvider>,
  );
  act(() => {
    readFailed(unanswered());
    vi.advanceTimersByTime(QUIET_MS);
  });
  expect(screen.getByRole('status')).toHaveTextContent('正在重新连接…');
});
