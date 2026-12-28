// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { RenderErrorFallback } from '@/components/RenderErrorFallback';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { parseRuntimeSiteConfig } from '@/config/site';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { setPageIsEarlier } from '@/lib/earlierRelease';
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

/** What the browser does when it cannot load a script the page asked for. */
async function scriptFails(src = '/_next/static/chunks/1335.110f42f2.js') {
  await act(async () => {
    const script = document.createElement('script');
    script.setAttribute('src', src);
    document.head.append(script);
    script.dispatchEvent(new Event('error'));
    script.remove();
    await vi.advanceTimersByTimeAsync(0);
  });
}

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
  setPageIsEarlier(false);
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

  it('says at once that the page needs a reload when a part of it is gone', async () => {
    mount();
    const retry = vi.fn();
    render(
      <>
        <PartWaiting failed retry={retry} />
        <RenderErrorFallback reset={retry} />
      </>,
    );
    expect(screen.getAllByRole('button', { name: 'Retry' })).toHaveLength(2);
    served.mockReturnValue(NEWER);
    await scriptFails();

    expect(
      screen.getAllByText('This page is from an earlier version. Reload it to go on.'),
    ).toHaveLength(3);
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    // Never by itself: the person may be typing.
    expect(reload).not.toHaveBeenCalled();
    for (const button of screen.getAllByRole('button', { name: 'Reload' })) fireEvent.click(button);
    expect(reload).toHaveBeenCalledTimes(3);
    expect(retry).not.toHaveBeenCalled();
  });

  it('comes back after Not now when a part is gone', async () => {
    mount();
    served.mockReturnValue(NEWER);
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
    await scriptFails();

    expect(screen.getByRole('status')).toHaveTextContent('This page is from an earlier version.');
  });

  it('keeps Retry while the connection is lost, also when a newer release is known', async () => {
    mount();
    render(<PartWaiting failed retry={vi.fn()} />);
    served.mockReturnValue(NEWER);
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);
    fetchMock.mockRejectedValueOnce(new TypeError('offline'));
    await scriptFails();

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('status')).toHaveTextContent('A new version is available.');
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText(/earlier version/)).not.toBeInTheDocument();

    await scriptFails();
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
  });

  it('leaves a part that failed on the current release to its own Retry', async () => {
    mount();
    render(<PartWaiting failed retry={vi.fn()} />);
    await scriptFails();
    await scriptFails('https://example.test/other.js');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText(/earlier version/)).not.toBeInTheDocument();

    // A later deployment is only news: that part failed for another reason.
    served.mockReturnValue(NEWER);
    await focusAfter(DEPLOYMENT_CHECK_GAP_MS);
    expect(screen.getByText('A new version is available.')).toBeInTheDocument();
    expect(screen.queryByText(/earlier version/)).not.toBeInTheDocument();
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
