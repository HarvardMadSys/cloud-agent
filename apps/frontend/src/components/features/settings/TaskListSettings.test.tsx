// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import {
  sidebarFoldStorageKey,
  useSidebarFoldPreference,
} from '@/components/features/agents/sidebar/sidebarFoldPreference';
import { TaskListSettings } from './TaskListSettings';

const auth = vi.hoisted(() => ({ userId: 'task-list-settings-user' as string | undefined }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useAuth: () => ({ state: { user: auth.userId ? { id: auth.userId } : null } }),
}));

let accountNumber = 0;

function renderSettings() {
  return render(
    <LocaleProvider>
      <TaskListSettings />
    </LocaleProvider>,
  );
}

const setting = () =>
  screen.getByRole('checkbox', { name: 'Fold the task list when a run starts' });

beforeEach(() => {
  localStorage.clear();
  auth.userId = `task-list-settings-${++accountNumber}`;
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('task list settings', () => {
  it('leaves the list as the reader left it until the owner turns folding on', () => {
    renderSettings();
    expect(screen.getByRole('region', { name: 'Task list' })).toBeInTheDocument();
    expect(setting()).not.toBeChecked();
    expect(setting()).toHaveAccessibleDescription(
      'The list closes as a run’s sandbox starts, giving the run the page’s full width. When this is off, the list stays as you left it.',
    );

    fireEvent.click(setting());
    expect(setting()).toBeChecked();
    expect(localStorage.getItem(sidebarFoldStorageKey(auth.userId!))).toBe('1');

    fireEvent.click(setting());
    expect(setting()).not.toBeChecked();
    expect(localStorage.getItem(sidebarFoldStorageKey(auth.userId!))).toBe('0');
  });

  it('keeps each account’s choice apart, and offers none while signed out', () => {
    const first = auth.userId!;
    localStorage.setItem(sidebarFoldStorageKey(first), '1');
    const view = renderSettings();
    expect(setting()).toBeChecked();

    auth.userId = 'another-account';
    view.rerender(
      <LocaleProvider>
        <TaskListSettings />
      </LocaleProvider>,
    );
    expect(setting()).not.toBeChecked();

    auth.userId = undefined;
    view.rerender(
      <LocaleProvider>
        <TaskListSettings />
      </LocaleProvider>,
    );
    expect(setting()).toBeDisabled();
    expect(localStorage.getItem(sidebarFoldStorageKey(first))).toBe('1');
  });

  it('is in Chinese for a Chinese reader', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    renderSettings();
    expect(
      await screen.findByRole('checkbox', { name: '运行开始时收起任务列表' }),
    ).not.toBeChecked();
    expect(screen.getByRole('region', { name: '任务列表' })).toBeInTheDocument();
  });
});

describe('the fold preference', () => {
  it('follows a choice made in another tab', () => {
    const { result } = renderHook(() => useSidebarFoldPreference('cross-tab'));
    expect(result.current[0]).toBe(false);

    act(() => {
      localStorage.setItem(sidebarFoldStorageKey('cross-tab'), '1');
      window.dispatchEvent(
        new StorageEvent('storage', { key: sidebarFoldStorageKey('cross-tab'), newValue: '1' }),
      );
    });
    expect(result.current[0]).toBe(true);
  });

  it('keeps a choice the browser will not store for the rest of the visit', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    const { result } = renderHook(() => useSidebarFoldPreference('blocked-storage'));

    act(() => result.current[1](true));
    expect(result.current[0]).toBe(true);
    expect(localStorage.getItem(sidebarFoldStorageKey('blocked-storage'))).toBeNull();
  });

  it('is off for an unknown account and changes nothing for it', () => {
    const { result } = renderHook(() => useSidebarFoldPreference(undefined));
    act(() => result.current[1](true));
    expect(result.current[0]).toBe(false);
    expect(localStorage.length).toBe(0);
  });
});
