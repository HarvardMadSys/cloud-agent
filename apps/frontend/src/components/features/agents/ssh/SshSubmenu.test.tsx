// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { loadDictionary } from '@/lib/i18n/translate';
import { SshSubmenu } from './SshSubmenu';
import type { SshChoice } from './useComposerSsh';

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

const CHOICES: SshChoice[] = [
  {
    id: 'srv-ready',
    name: 'gpu',
    login: 'ubuntu@93.184.216.34:22',
    selected: false,
    blocked: false,
    checkFailed: false,
  },
  { id: 'srv-new', name: 'lab', login: '', selected: false, blocked: true, checkFailed: false },
  { id: 'srv-bad', name: 'db', login: '', selected: false, blocked: true, checkFailed: true },
];

function renderMenu() {
  render(
    <LocaleProvider>
      <SshSubmenu
        choices={CHOICES}
        loading={false}
        saving={false}
        error={null}
        onToggle={vi.fn()}
        onRetry={vi.fn()}
      />
    </LocaleProvider>,
  );
  return (name: string) => within(screen.getByText(name).closest('li')!);
}

describe('SshSubmenu', () => {
  afterEach(() => {
    cleanup();
    localStorage.clear();
  });

  it('says a server whose check failed is not merely unchecked', () => {
    const row = renderMenu();

    expect(row('gpu').getByText('ubuntu@93.184.216.34:22')).toBeInTheDocument();
    expect(row('gpu').getByRole('switch', { name: 'gpu' })).toBeInTheDocument();
    expect(row('lab').getByText('Not checked')).toBeInTheDocument();
    expect(row('db').getByText('Check failed')).toBeInTheDocument();
    expect(row('db').queryByText('Not checked')).not.toBeInTheDocument();
    // Neither can be turned on until a check passes.
    expect(row('lab').queryByRole('switch')).not.toBeInTheDocument();
    expect(row('db').queryByRole('switch')).not.toBeInTheDocument();
  });

  it('says so in Chinese too', async () => {
    localStorage.setItem('agents.locale', 'zh-CN');
    const row = renderMenu();

    expect(await row('lab').findByText('待检测')).toBeInTheDocument();
    expect(row('db').getByText('检测失败')).toBeInTheDocument();
  });
});
