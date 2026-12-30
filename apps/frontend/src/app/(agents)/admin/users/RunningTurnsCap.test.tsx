// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import type { AccountEntry, RunningTurns } from '@/lib/api/accounts';
import * as admin from '@/lib/api/accountAdmin';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { LanguageMenu } from '@/test/locale';
import { RunningTurnsCap } from './RunningTurnsCap';

vi.mock('@/lib/api/accountAdmin', () => ({ saveRunningTurns: vi.fn() }));

const account = (running_turns: RunningTurns, version = 7): AccountEntry => ({
  id: '01ARZ3NDEKTSV4RRFFQ69G5FAV',
  email: 'user@example.edu',
  email_verified: true,
  status: 'active',
  is_admin: false,
  waitlist: {
    status: 'approved',
    purpose: '',
    review_reason: null,
    version,
    submitted_at: null,
    reviewed_at: null,
  },
  created_at: '2026-10-01T12:00:00Z',
  running_turns,
});
const byDefault = account({ mode: 'default', limit: null, default_limit: 3 });

const field = () => screen.getByRole('combobox', { name: /Running turns limit/ });
const save = () => screen.getByRole('button', { name: 'Save limit' });
const number = () => screen.getByRole('spinbutton', { name: 'Limit' });

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  window.localStorage.clear();
  vi.mocked(admin.saveRunningTurns).mockResolvedValue(byDefault);
});
afterEach(() => cleanup());

describe("an account's limit on running turns", () => {
  it('names the default it would follow, and keeps it apart from no limit', () => {
    render(<RunningTurnsCap tellUnsaved={vi.fn()} account={byDefault} onSaved={vi.fn()} />);
    expect(field()).toHaveTextContent('Use the default (3)');
    expect(optionNames(field())).toEqual([
      'Use the default (3)',
      'No limit for this account',
      'A limit for this account',
    ]);
    expect(save()).toBeDisabled();
    cleanup();
    const free = account({ mode: 'default', limit: null, default_limit: null });
    render(<RunningTurnsCap tellUnsaved={vi.fn()} account={free} onSaved={vi.fn()} />);
    expect(field()).toHaveTextContent('Use the default (no limit)');
  });

  it('saves no limit, a number, and the default again', async () => {
    const saved = vi.fn();
    const view = render(
      <RunningTurnsCap tellUnsaved={vi.fn()} account={byDefault} onSaved={saved} />,
    );
    chooseOption(field(), 'No limit for this account');
    fireEvent.click(save());
    await waitFor(() => expect(saved).toHaveBeenCalledTimes(1));
    expect(admin.saveRunningTurns).toHaveBeenLastCalledWith(byDefault, { mode: 'unlimited' });

    chooseOption(field(), 'A limit for this account');
    expect(save()).toBeDisabled();
    fireEvent.change(number(), { target: { value: '5' } });
    fireEvent.click(save());
    await waitFor(() => expect(saved).toHaveBeenCalledTimes(2));
    expect(admin.saveRunningTurns).toHaveBeenLastCalledWith(byDefault, {
      mode: 'limited',
      limit: 5,
    });

    // Read again after the save, at the account's new version.
    const limited = account({ mode: 'limited', limit: 5, default_limit: 3 }, 8);
    view.rerender(<RunningTurnsCap tellUnsaved={vi.fn()} account={limited} onSaved={saved} />);
    expect(number()).toHaveValue(5);
    expect(save()).toBeDisabled();
    chooseOption(field(), 'Use the default (3)');
    fireEvent.click(save());
    await waitFor(() => expect(saved).toHaveBeenCalledTimes(3));
    expect(admin.saveRunningTurns).toHaveBeenLastCalledWith(limited, { mode: 'default' });
  });

  it('keeps what is entered when something else of the account changes, and tells of it', () => {
    const tell = vi.fn();
    const draw = (entry: AccountEntry) => (
      <RunningTurnsCap tellUnsaved={tell} account={entry} onSaved={vi.fn()} />
    );
    const { rerender } = render(draw(byDefault));
    expect(tell).not.toHaveBeenCalled();
    chooseOption(field(), 'A limit for this account');
    fireEvent.change(number(), { target: { value: '7' } });
    expect(tell).toHaveBeenLastCalledWith('adminAccounts.runningTurns.label', true);
    rerender(draw(account({ mode: 'default', limit: null, default_limit: 3 }, 9)));
    expect(number()).toHaveValue(7);

    // Somebody else has saved another limit.
    rerender(draw(account({ mode: 'limited', limit: 5, default_limit: 3 }, 10)));
    expect(number()).toHaveValue(5);
    expect(tell).toHaveBeenLastCalledWith('adminAccounts.runningTurns.label', false);
  });

  it.each(['0', '-2', '1.5', '10001'])('refuses %s', (typed) => {
    render(<RunningTurnsCap tellUnsaved={vi.fn()} account={byDefault} onSaved={vi.fn()} />);
    chooseOption(field(), 'A limit for this account');
    fireEvent.change(number(), { target: { value: typed } });
    expect(save()).toBeDisabled();
    expect(number()).toBeInvalid();
    expect(screen.getByText('Enter a whole number from 1 to 10000.')).toBeInTheDocument();
  });

  it('shows why a change was refused', async () => {
    vi.mocked(admin.saveRunningTurns).mockRejectedValue(
      new APIError('version_conflict', 'The account changed since it was read.', 409),
    );
    const saved = vi.fn();
    render(<RunningTurnsCap tellUnsaved={vi.fn()} account={byDefault} onSaved={saved} />);
    chooseOption(field(), 'No limit for this account');
    fireEvent.click(save());
    expect(await screen.findByText('The account changed since it was read.')).toBeInTheDocument();
    expect(saved).not.toHaveBeenCalled();
  });

  it('is not offered for an erased account', () => {
    const erased = { ...byDefault, erased_at: '2026-12-01T12:00:00Z' };
    const { container } = render(
      <RunningTurnsCap tellUnsaved={vi.fn()} account={erased} onSaved={vi.fn()} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("follows the administrator's language", () => {
    render(
      <LocaleProvider>
        <LanguageMenu />
        <RunningTurnsCap tellUnsaved={vi.fn()} account={byDefault} onSaved={vi.fn()} />
      </LocaleProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(screen.getByRole('combobox', { name: /同时运行的轮次上限/ })).toHaveTextContent(
      '使用默认值（3）',
    );
    expect(screen.getByRole('button', { name: '保存上限' })).toBeDisabled();
  });
});
