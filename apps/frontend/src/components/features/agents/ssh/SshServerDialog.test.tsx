// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { loadDictionary } from '@/lib/i18n/translate';
import { LanguageMenu } from '@/test/locale';
import { SshServerDialog } from './SshServerDialog';

vi.mock('@/lib/api/sshServers', () => ({
  createSshServer: vi.fn(),
  updateSshServer: vi.fn(),
}));

const NAME_RULE =
  '2 to 32 characters: lowercase letters, digits and hyphens, starting with a letter.';
const USERNAME_RULE =
  'Up to 32 characters: letters, digits, dots, underscores and hyphens, not starting with a hyphen.';

describe('SshServerDialog', () => {
  // Chinese loads on demand, and the language test reads it synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    localStorage.clear();
  });

  function renderDialog() {
    return render(
      <LocaleProvider>
        <LanguageMenu />
        <SshServerDialog server={null} onClose={() => {}} onSaved={() => {}} />
      </LocaleProvider>,
    );
  }

  it('states which names and usernames it takes, under each field and in the browser’s refusal', () => {
    renderDialog();
    const name = screen.getByRole('textbox', { name: 'Name' });
    const username = screen.getByRole('textbox', { name: 'Username' });

    // The browser adds the title to its own "Please match the requested format."
    expect(name).toHaveAccessibleDescription(expect.stringContaining(NAME_RULE));
    expect(name).toHaveAttribute('title', NAME_RULE);
    expect(username).toHaveAccessibleDescription(USERNAME_RULE);
    expect(username).toHaveAttribute('title', USERNAME_RULE);
  });

  it('refuses a name outside the rule in the browser', () => {
    renderDialog();
    const name = screen.getByRole('textbox', { name: 'Name' });
    fireEvent.change(name, { target: { value: 'My Server' } });

    expect(name).toBeInvalid();
    fireEvent.change(name, { target: { value: 'my-server' } });
    expect(name).toBeValid();
  });

  it('states the rules in the chosen language', () => {
    renderDialog();
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));

    const name = screen.getByRole('textbox', { name: '名称' });
    const username = screen.getByRole('textbox', { name: '用户名' });
    expect(name).toHaveAttribute('title', '2 到 32 个字符：小写字母、数字和连字符，以字母开头。');
    expect(username).toHaveAttribute(
      'title',
      '最多 32 个字符：字母、数字、点、下划线和连字符，不能以连字符开头。',
    );
  });
});
