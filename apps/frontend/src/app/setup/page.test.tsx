// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { signedOutPage } from '@/test/signedOutPage';
import SetupPage from './page';

vi.mock('server-only', () => ({}));
vi.mock('next/navigation', () => ({
  usePathname: () => '/setup',
  useRouter: () => ({}),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock('../(agents)/admin/settings/ConfigurationSetup', () => ({
  ConfigurationSetup: ({
    recoveryToken,
    onDenied,
  }: {
    recoveryToken: string;
    onDenied: () => void;
  }) => (
    <div>
      <span>Settings editor unlocked</span>
      <span data-testid="has-token">{Boolean(recoveryToken).toString()}</span>
      <button onClick={onDenied}>Simulate access denial</button>
    </div>
  ),
}));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe('administrator recovery setup', () => {
  it('requires a token, clears its input after unlocking, and removes access when locked', () => {
    const store = vi.spyOn(Storage.prototype, 'setItem');
    render(<SetupPage />);
    expect(screen.queryByText('Settings editor unlocked')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Administrator setup' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'About Administrator recovery token' }));
    expect(
      screen.getByRole('dialog', { name: 'About Administrator recovery token' }),
    ).toHaveTextContent('Reloading or locking setup clears it.');
    expect(screen.queryByText(/before Gateway sign-in/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Administrator recovery token'), {
      target: { value: 'test-private-recovery-token' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Unlock setup' }));
    expect(screen.getByText('Settings editor unlocked')).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent('test-private-recovery-token');
    expect(screen.queryByLabelText('Administrator recovery token')).not.toBeInTheDocument();
    expect(store).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Lock setup' }));
    expect(screen.getByLabelText('Administrator recovery token')).toHaveValue('');
    expect(screen.queryByText('Settings editor unlocked')).not.toBeInTheDocument();
  });

  it('is in Chinese throughout for a reader of Chinese', async () => {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    vi.stubGlobal('fetch', async () => new Response('{}', { status: 503 }));
    const { page, lacks } = await signedOutPage('setup');
    render(page);
    const token = () => screen.getByLabelText('管理员恢复令牌');
    const unlock = () => {
      fireEvent.change(token(), { target: { value: 'invalid-token' } });
      fireEvent.click(screen.getByRole('button', { name: '解锁设置' }));
    };

    expect(screen.getByRole('heading', { name: '管理员设置' })).toBeInTheDocument();
    expect(screen.getByText('请使用部署此服务时提供的恢复令牌。')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '关于管理员恢复令牌' }));
    expect(screen.getByRole('dialog', { name: '关于管理员恢复令牌' })).toHaveTextContent(
      '重新加载页面或锁定设置后，令牌即被清除。',
    );
    unlock();
    expect(screen.getByRole('link', { name: '前往登录' })).toHaveAttribute('href', '/login');
    fireEvent.click(screen.getByRole('button', { name: '锁定设置' }));
    unlock();
    fireEvent.click(screen.getByRole('button', { name: 'Simulate access denial' }));
    expect(screen.getByRole('alert')).toHaveTextContent('恢复令牌未被接受。');
    expect(document.title).toContain('管理员设置');
    expect(document.documentElement).toHaveAttribute('lang', 'zh-Hans');
    // The server sends every string, so nothing is in English until the language has loaded.
    expect([...lacks]).toEqual([]);
  });

  it('drops recovery access when the administrator token is rejected', () => {
    render(<SetupPage />);
    fireEvent.change(screen.getByLabelText('Administrator recovery token'), {
      target: { value: 'invalid-token' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Unlock setup' }));
    fireEvent.click(screen.getByRole('button', { name: 'Simulate access denial' }));
    expect(screen.queryByText('Settings editor unlocked')).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('The recovery token was not accepted.');
    expect(screen.getByLabelText('Administrator recovery token')).toHaveValue('');
  });
});
