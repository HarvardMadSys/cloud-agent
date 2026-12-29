// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { RouterContext } from 'next/dist/shared/lib/router-context.shared-runtime';
import type { NextRouter } from 'next/router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { BackLink } from './BackLink';

afterEach(cleanup);

/** The link with a router, which opens the pages it leads to with `push`. */
function LinkInTab({ href, push }: { href: string; push: (page: string) => Promise<boolean> }) {
  const router = { push, prefetch: () => Promise.resolve() };
  return (
    <RouterContext.Provider value={router as unknown as NextRouter}>
      <BackLink href={href}>Users</BackLink>
    </RouterContext.Provider>
  );
}

describe('a way back', () => {
  it('links to the page above', () => {
    render(<BackLink href="/admin/sandboxes">All sandboxes</BackLink>);
    expect(screen.getByRole('link', { name: 'All sandboxes' })).toHaveAttribute(
      'href',
      '/admin/sandboxes',
    );
  });

  describe('in a tab that came from', () => {
    const go = vi.spyOn(window.history, 'go').mockImplementation(() => {});
    afterEach(() => {
      vi.unstubAllGlobals();
      window.history.replaceState(null, '', '/');
    });

    /**
     * What a press on the link to `href` does in a tab that was at `pages` one after another, the
     * last of them now: which page it opens, or how many entries it goes back. Null where it is
     * left to the browser.
     */
    function press(href: string, pages: (string | null)[], keys = {}) {
      window.history.replaceState(null, '', pages.at(-1));
      const entries = pages.map((page) => ({
        url: page && new URL(page, window.location.href).href,
      }));
      vi.stubGlobal('navigation', {
        currentEntry: { index: pages.length - 1 },
        entries: () => entries,
      });
      return pressed(href, keys);
    }
    function pressed(href: string, keys = {}) {
      go.mockClear();
      const push = vi.fn<(page: string) => Promise<boolean>>().mockResolvedValue(true);
      render(<LinkInTab href={href} push={push} />);
      const stay = (event: Event) => event.preventDefault();
      window.addEventListener('click', stay);
      fireEvent.click(screen.getByRole('link', { name: 'Users' }), keys);
      window.removeEventListener('click', stay);
      cleanup();
      const opened = push.mock.calls.map(([page]) => page);
      return [...opened, ...go.mock.calls.map(([steps]) => steps)].join() || null;
    }
    const ONE = '/admin/users/one';

    it('that page, whatever its filters, goes back to it', () => {
      expect(press('/admin/users', ['/admin/users', ONE])).toBe('-1');
      expect(press('/admin/users', ['/admin/users?view=waiting&q=lab', ONE])).toBe('-1');
      expect(press('/admin/users?q=lab', ['/admin/users?view=waiting&q=lab', ONE])).toBe('-1');
    });

    it('that page passes the other entries of this one', () => {
      // A sheet that was open over it on a phone, other filters, and a server's tabs.
      expect(press('/admin/users', ['/admin/users', ONE, ONE, `${ONE}?tab=teams`])).toBe('-3');
      const tabs = ['/admin/servers', '/admin/servers/a', '/admin/servers/a/history'];
      expect(press('/admin/servers', [...tabs, '/admin/servers/a/lease'])).toBe('-3');
      expect(press('/admin/servers', [...tabs, '/admin/servers/b'])).toBe('/admin/servers');
      expect(press('/admin/users', [ONE, ONE])).toBe('/admin/users');
    });

    it('that page reads its days as times', () => {
      const from = (query: string) =>
        press(
          '/admin/activity?state=failed&since=2026-12-01T10:00:00.120000Z&until=2026-12-02T10:00:00Z',
          [`/admin/activity?state=failed${query}`, '/admin/sessions/one'],
        );
      expect(from('&days=7')).toBe('-1');
      expect(from('&since=2026-12-01T10:00:00.120Z&until=2026-12-02T10:00:00.000Z')).toBe('-1');
      // The task was opened from some hours of the list's days.
      expect(from('&since=2026-12-01T00:00:00Z&until=2026-12-03T00:00:00Z')).toBe('-1');
      expect(from('&since=2026-12-02T00:00:00Z&until=2026-12-03T00:00:00Z')).toContain('/admin');
      expect(from('&since=2026-12-01T00:00:00Z&until=2026-12-02T00:00:00Z')).toContain('/admin');
    });

    it('that page goes back once for two presses, and again where nothing came of it', () => {
      go.mockClear();
      window.history.replaceState(null, '', ONE);
      let index = 2;
      const url = new URL('/admin/users', window.location.href).href;
      const entries = [{ url }, { url }, { url: window.location.href }];
      vi.stubGlobal('navigation', {
        get currentEntry() {
          return { index };
        },
        entries: () => entries,
      });
      vi.useFakeTimers();
      render(<LinkInTab href="/admin/users" push={vi.fn()} />);
      const link = screen.getByRole('link', { name: 'Users' });
      fireEvent.click(link);
      fireEvent.click(link);
      expect(go).toHaveBeenCalledTimes(1);
      vi.advanceTimersByTime(1_500);
      fireEvent.click(link);
      expect(go).toHaveBeenCalledTimes(2);
      // The question whether to leave was open over the page, and answered with Stay.
      index = 3;
      entries.push({ url: window.location.href });
      vi.advanceTimersByTime(1_500);
      fireEvent.click(link);
      expect(go.mock.calls).toEqual([[-1], [-1], [-2]]);
      // The browser is back, and the page it left still on screen.
      index = 1;
      vi.advanceTimersByTime(5_000);
      fireEvent.click(link);
      expect(go).toHaveBeenCalledTimes(3);
      vi.useRealTimers();
    });

    it('elsewhere, or from other filters than it names, is a link', () => {
      expect(press('/admin/users', ['/admin/users', '/admin/users/teams', '/admin/runs/a'])).toBe(
        '/admin/users',
      );
      expect(press('/admin/users?q=lab', ['/admin/users?q=office', ONE])).toBe(
        '/admin/users?q=lab',
      );
      // Another tab of the settings than the one it names.
      expect(press('/admin/settings?tab=apps', ['/admin/settings', '/admin/setup'])).toBe(
        '/admin/settings?tab=apps',
      );
      expect(press('/admin/users', [null, ONE])).toBe('/admin/users');
    });

    it('that page leaves the keys for another tab to the browser', () => {
      expect(press('/admin/users', ['/admin/users', ONE], { ctrlKey: true })).toBeNull();
      expect(press('/admin/users', ['/admin/users', ONE], { metaKey: true })).toBeNull();
    });

    it('nowhere, or that the browser does not tell of, is a link', () => {
      vi.stubGlobal('navigation', { currentEntry: { index: 0 }, entries: () => [{ url: '' }] });
      expect(pressed('/admin/users')).toBe('/admin/users');
      vi.stubGlobal('navigation', undefined);
      expect(pressed('/admin/users')).toBe('/admin/users');
    });
  });

  it('is a button where the view it goes back to has no address', () => {
    const back = vi.fn();
    render(<BackLink onClick={back}>Overview</BackLink>);
    fireEvent.click(screen.getByRole('button', { name: 'Overview' }));
    expect(back).toHaveBeenCalledTimes(1);
  });
});
