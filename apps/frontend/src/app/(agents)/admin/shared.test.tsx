// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { setBrowserNumberLocale } from '@/test/browserNumberLocale';
import { inTimeZone } from '@/test/timeZone';
import { APIError } from '@/lib/utils/errors';

import {
  accessDenied,
  AdminRequired,
  ago,
  LoadMore,
  number,
  RetryAlert,
  timeTitle,
} from './shared';

afterEach(cleanup);

describe('list row helpers', () => {
  inTimeZone('America/New_York');
  const now = Date.parse('2026-09-28T12:00:00Z');

  it('says how long ago in the few characters a row can afford', () => {
    expect(ago('2026-09-28T11:59:40Z', now)).toBe('just now');
    expect(ago('2026-09-28T11:56:00Z', now)).toBe('4m ago');
    expect(ago('2026-09-28T07:00:00Z', now)).toBe('5h ago');
    expect(ago('2026-09-25T12:00:00Z', now)).toBe('3d ago');
    // 02:00 UTC on the 15th is still the 14th in New York.
    expect(ago('2026-09-15T02:00:00Z', now)).toBe('Sep 14');
    expect(ago(null, now)).toBe('Unavailable');
  });

  it('says a count in English, as the words around it are, in a German browser', () => {
    setBrowserNumberLocale('de-DE');
    // What a page that names no language says there.
    expect((1_234_567).toLocaleString()).toBe('1.234.567');
    expect(number(1_234_567)).toBe('1,234,567');
    expect(number(-1_234.5)).toBe('-1,234.5');
  });
});

describe('a time per row', () => {
  inTimeZone('America/New_York');
  const instant = '2026-09-28T12:00:00Z';
  const inNewYork = 'Sep 28, 2026, 8:00:00 AM EDT\nSep 28, 2026, 12:00:00 PM UTC';

  it('formats a list with one formatter per zone, not one per row', () => {
    const Native = Intl.DateTimeFormat;
    function make(locale?: Intl.LocalesArgument, options?: Intl.DateTimeFormatOptions) {
      return new Native(locale, options);
    }
    const makes = [
      vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(make as typeof Intl.DateTimeFormat),
      // These make one on every call.
      vi.spyOn(Date.prototype, 'toLocaleString'),
      vi.spyOn(Date.prototype, 'toLocaleDateString'),
    ];
    onTestFinished(() => makes.forEach((spy) => spy.mockRestore()));
    const titles = Array.from({ length: 50 }, () => timeTitle(instant));
    expect(new Set(titles)).toEqual(new Set([inNewYork]));
    expect(makes.reduce((sum, spy) => sum + spy.mock.calls.length, 0)).toBe(2);
  });

  it("follows the viewer's time zone when it changes", async () => {
    expect(timeTitle(instant)).toBe(inNewYork);
    await Promise.resolve();
    process.env.TZ = 'Asia/Shanghai';
    onTestFinished(() => {
      process.env.TZ = 'America/New_York';
    });
    expect(timeTitle(instant)).toMatch(/^Sep 28, 2026, 8:00:00 PM GMT\+8\n/);
  });
});

describe('access check', () => {
  it.each([401, 403])('reads a %i refusal as lost admin access', (status) => {
    expect(accessDenied(new APIError('FORBIDDEN', 'Admin access required', status))).toBe(true);
  });

  it.each([undefined, 400, 404, 409, 500])(
    'reads a %s refusal as an ordinary failure',
    (status) => {
      expect(accessDenied(new APIError('ERROR', 'Failed', status))).toBe(false);
    },
  );

  it('needs an API error, not only its status', () => {
    expect(accessDenied({ statusCode: 403 })).toBe(false);
    expect(accessDenied(Object.assign(new Error('Forbidden'), { statusCode: 403 }))).toBe(false);
    expect(accessDenied(new Error('Forbidden'))).toBe(false);
    expect(accessDenied(null)).toBe(false);
    expect(accessDenied(undefined)).toBe(false);
  });
});

describe('admin access required', () => {
  it('names no page by default, in English', () => {
    render(<AdminRequired />);
    const heading = screen.getByRole('heading', { level: 1, name: 'Admin access required' });
    expect(heading.parentElement).toHaveAttribute('lang', 'en');
    expect(heading.nextElementSibling).toHaveTextContent(/^This page is visible to admins only\.$/);
  });

  it("says a page's own sentence in place of the default", () => {
    render(<AdminRequired message="The audit log is visible to admins only." />);
    expect(screen.getByRole('heading', { name: 'Admin access required' })).toBeVisible();
    expect(screen.getByText('The audit log is visible to admins only.')).toBeVisible();
    expect(screen.queryByText('This page is visible to admins only.')).not.toBeInTheDocument();
  });
});

describe('retry alert', () => {
  it('announces the failure and reads again on Retry', () => {
    const retry = vi.fn();
    render(<RetryAlert onRetry={retry}>Could not read the audit log.</RetryAlert>);
    expect(screen.getByRole('alert')).toHaveTextContent('Could not read the audit log.');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledTimes(1);
    // A retry starts a read of its own: the click event is not passed on.
    expect(retry).toHaveBeenCalledWith();
  });

  it('shows no Retry without a way to read again', () => {
    render(<RetryAlert>Initial duration must be a whole number from 1 to 168 hours.</RetryAlert>);
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Initial duration must be a whole number from 1 to 168 hours.',
    );
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});

describe('load more', () => {
  it('reads the next page on a click, without passing the click on', () => {
    const load = vi.fn();
    render(
      <LoadMore loading={false} onClick={load}>
        Load more turns
      </LoadMore>,
    );
    const button = screen.getByRole('button', { name: 'Load more turns' });
    expect(button).toBeEnabled();
    expect(button).toHaveClass('ui-button', 'ui-button-secondary');
    fireEvent.click(button);
    expect(load).toHaveBeenCalledTimes(1);
    expect(load).toHaveBeenCalledWith();
  });

  it('says Loading… and takes no click while a page is read', () => {
    const load = vi.fn();
    render(
      <LoadMore loading onClick={load} className="self-start">
        Show older
      </LoadMore>,
    );
    const button = screen.getByRole('button', { name: 'Loading…' });
    expect(button).toBeDisabled();
    expect(button).toHaveClass('ui-button', 'ui-button-secondary', 'self-start');
    fireEvent.click(button);
    expect(load).not.toHaveBeenCalled();
  });
});
