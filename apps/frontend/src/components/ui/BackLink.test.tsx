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
    const back = vi.spyOn(window.history, 'back').mockImplementation(() => {});
    afterEach(() => vi.unstubAllGlobals());

    /**
     * What a press on the link to `href` does in a tab that was at `before` until now: which page
     * it opens, or `Back`. Null where it is left to the browser.
     */
    function press(href: string, before: string | null, keys = {}) {
      vi.stubGlobal('navigation', {
        currentEntry: { index: 1 },
        entries: () => [
          { url: before && new URL(before, window.location.href).href },
          { url: window.location.href },
        ],
      });
      return pressed(href, keys);
    }
    function pressed(href: string, keys = {}) {
      back.mockClear();
      const push = vi.fn<(page: string) => Promise<boolean>>().mockResolvedValue(true);
      render(<LinkInTab href={href} push={push} />);
      const stay = (event: Event) => event.preventDefault();
      window.addEventListener('click', stay);
      fireEvent.click(screen.getByRole('link', { name: 'Users' }), keys);
      window.removeEventListener('click', stay);
      cleanup();
      const opened = push.mock.calls.map(([page]) => page);
      return [...opened, ...back.mock.calls.map(() => 'Back')].join() || null;
    }

    it('that page, whatever its filters, is the Back of the browser', () => {
      expect(press('/admin/users', '/admin/users')).toBe('Back');
      expect(press('/admin/users', '/admin/users?view=waiting&q=lab')).toBe('Back');
      expect(press('/admin/users?q=lab', '/admin/users?view=waiting&q=lab')).toBe('Back');
      // A task's page knows the days of Activity as dates.
      const dates = '/admin/activity?since=2026-12-01&state=failed';
      expect(press(dates, '/admin/activity?days=7&state=failed')).toBe('Back');
    });

    it('that page goes back once for two presses, and again where nothing came of it', () => {
      back.mockClear();
      let index = 2;
      const url = new URL('/admin/users', window.location.href).href;
      const entries = () => [{ url }, { url }, { url: window.location.href }];
      vi.stubGlobal('navigation', {
        get currentEntry() {
          return { index };
        },
        entries,
      });
      vi.useFakeTimers();
      render(<LinkInTab href="/admin/users" push={vi.fn()} />);
      const link = screen.getByRole('link', { name: 'Users' });
      fireEvent.click(link);
      fireEvent.click(link);
      expect(back).toHaveBeenCalledTimes(1);
      vi.advanceTimersByTime(1_500);
      fireEvent.click(link);
      expect(back).toHaveBeenCalledTimes(2);
      // The browser is back, and the page it left still on screen.
      index = 1;
      vi.advanceTimersByTime(5_000);
      fireEvent.click(link);
      expect(back).toHaveBeenCalledTimes(2);
      vi.useRealTimers();
    });

    it('elsewhere, or from other filters than it names, is a link', () => {
      expect(press('/admin/users', '/admin/users/teams')).toBe('/admin/users');
      expect(press('/admin/users?q=lab', '/admin/users?q=office')).toBe('/admin/users?q=lab');
      expect(press('/admin/users', null)).toBe('/admin/users');
    });

    it('that page leaves the keys for another tab to the browser', () => {
      expect(press('/admin/users', '/admin/users', { ctrlKey: true })).toBeNull();
      expect(press('/admin/users', '/admin/users', { metaKey: true })).toBeNull();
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
