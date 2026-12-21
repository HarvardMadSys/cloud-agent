// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { parseRuntimeSiteConfig } from '@/config/site';
import { loadDictionary } from '@/lib/i18n/translate';
import { QUIET_MS, readAnswered, readFailed } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';

import { PUSH_BATCH_MS, receiveHint, receiveSync, resetAgentPush } from './agentPush';
import { DEPLOYMENT_CHECK_GAP_MS, NewVersionNotice } from './NewVersionNotice';

const RENDERED = 'a'.repeat(40);
const NEWER = 'b'.repeat(40);

const served = vi.fn<() => string>();
const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
  Response.json({ version: served() }),
);
const reload = vi.fn();
const originalLocation = window.location;

function mount(version = RENDERED) {
  render(
    <SiteConfigProvider config={parseRuntimeSiteConfig({ AGENT_DEPLOYMENT_SHA: version })}>
      <NewVersionNotice />
    </SiteConfigProvider>,
  );
}

/** Let `ms` pass, then let the window gain focus. */
async function focusAfter(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
    window.dispatchEvent(new Event('focus'));
    await vi.advanceTimersByTimeAsync(0);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-12-20T12:00:00Z'));
  resetAgentPush();
  localStorage.clear();
  served.mockReset().mockReturnValue(RENDERED);
  fetchMock.mockClear();
  reload.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  Object.defineProperty(window, 'location', {
    value: { ...originalLocation, reload },
    writable: true,
    configurable: true,
  });
});

afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  Object.defineProperty(window, 'location', {
    value: originalLocation,
    writable: true,
    configurable: true,
  });
});

describe('NewVersionNotice', () => {
  it('offers a reload once the server runs another deployment', async () => {
    mount();
    served.mockReturnValue(NEWER);
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);

    expect(fetchMock).toHaveBeenCalledExactlyOnceWith('/deployment', { cache: 'no-store' });
    expect(screen.getByRole('status')).toHaveTextContent('A new version is available.');
    fireEvent.click(screen.getByRole('button', { name: 'Reload' }));
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('stays hidden while the server runs the deployment that rendered the page', async () => {
    mount();
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('asks at most once a minute, and not just after the page loaded', async () => {
    mount();
    await focusAfter(10_000);
    expect(fetchMock).not.toHaveBeenCalled();

    await focusAfter(DEPLOYMENT_CHECK_GAP_MS - 10_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(DEPLOYMENT_CHECK_GAP_MS - 1);
      document.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('online'));
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    served.mockReturnValue(NEWER);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
      document.dispatchEvent(new Event('visibilitychange'));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('status')).toHaveTextContent('A new version is available.');

    // Found once, it stays found and asks no more.
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('asks when the change stream connects again, and not for other pushes', async () => {
    mount();
    served.mockReturnValue(NEWER);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(DEPLOYMENT_CHECK_GAP_MS);
      receiveHint('queue', 'thread-1');
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    expect(fetchMock).not.toHaveBeenCalled();

    await act(async () => {
      receiveSync();
      await vi.advanceTimersByTimeAsync(PUSH_BATCH_MS);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('status')).toHaveTextContent('A new version is available.');
  });

  it('never asks when the page was rendered without a version', async () => {
    mount('');
    served.mockReturnValue(NEWER);
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);

    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('shows nothing when the server does not say which deployment it runs', async () => {
    mount();
    served.mockReturnValue('');
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);
    fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('waits while the shell says it is reconnecting, and offers the reload once the server answers', async () => {
    mount();
    served.mockReturnValue(NEWER);
    act(() => {
      readFailed(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502: Bad Gateway', 502));
    });
    // The web server already runs the new deployment while the API restarts.
    await focusAfter(Math.max(DEPLOYMENT_CHECK_GAP_MS, QUIET_MS));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();

    act(() => readAnswered());
    expect(screen.getByRole('status')).toHaveTextContent('A new version is available.');
  });

  it('closes for this page on Not now, without reloading', async () => {
    mount();
    served.mockReturnValue(NEWER);
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);

    fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
  });

  it('speaks the reader’s language', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem('agents.locale', 'zh-CN');
    render(
      <LocaleProvider>
        <SiteConfigProvider config={parseRuntimeSiteConfig({ AGENT_DEPLOYMENT_SHA: RENDERED })}>
          <NewVersionNotice />
        </SiteConfigProvider>
      </LocaleProvider>,
    );
    served.mockReturnValue(NEWER);
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);

    expect(screen.getByRole('status')).toHaveTextContent('有新版本可用。');
    expect(screen.getByRole('button', { name: '重新加载' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '以后再说' })).toBeInTheDocument();
  });
});
