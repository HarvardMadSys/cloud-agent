// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useState } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { WorkspaceTabBar } from './WorkspaceTabBar';
import type { SideChatTab, WorkspaceTab } from './useWorkspaceTabs';

vi.mock('@/lib/api/agents', () => ({ listSideChats: async () => [] }));

afterEach(cleanup);

function WorkspaceTabs({ initialChats = [] }: { initialChats?: SideChatTab[] }) {
  const [selected, setSelected] = useState<WorkspaceTab>('git');
  const [chats, setChats] = useState(initialChats);
  return (
    <>
      <WorkspaceTabBar
        selected={selected}
        chats={chats}
        threadId="main"
        open
        diffCount={3}
        onSelect={setSelected}
        onAdd={() => {
          setChats([{ id: 'side-chat-1', number: 1 }]);
          setSelected('side-chat-1');
          return 'side-chat-1';
        }}
        onClose={(id) => {
          setChats((current) => current.filter((chat) => chat.id !== id));
          setSelected('git');
          return 'git';
        }}
      />
      <div id={`workspace-panel-${selected}`} role="tabpanel" />
    </>
  );
}

it('keeps one tab stop and moves selection with arrows, Home, and End', () => {
  render(<WorkspaceTabs />);
  const tabs = within(screen.getByRole('tablist', { name: 'Workspace views' })).getAllByRole('tab');
  tabs[0].focus();
  expect(tabs.filter((tab) => tab.tabIndex === 0)).toEqual([tabs[0]]);
  expect(tabs[0]).toHaveAttribute('aria-controls', screen.getByRole('tabpanel').id);

  const last = tabs.length - 1;
  fireEvent.keyDown(tabs[0], { key: 'ArrowLeft' });
  expect(tabs[last]).toHaveFocus();
  expect(tabs[last]).toHaveAttribute('aria-selected', 'true');
  expect(tabs.filter((tab) => tab.tabIndex === 0)).toEqual([tabs[last]]);

  fireEvent.keyDown(tabs[last], { key: 'ArrowRight' });
  expect(tabs[0]).toHaveFocus();
  fireEvent.keyDown(tabs[0], { key: 'End' });
  expect(tabs[last]).toHaveFocus();
  fireEvent.keyDown(tabs[last], { key: 'Home' });
  expect(tabs[0]).toHaveFocus();
});

it('focuses a newly opened chat and returns focus to a surviving tab when closed', () => {
  render(<WorkspaceTabs />);
  fireEvent.click(screen.getByRole('button', { name: /New side chat/i }));
  const chat = screen.getByRole('tab', { name: /Side chat/i });
  expect(chat).toHaveFocus();
  expect(chat).toHaveAttribute('aria-selected', 'true');
  expect(chat).toHaveAttribute('aria-controls', screen.getByRole('tabpanel').id);

  fireEvent.click(screen.getByRole('button', { name: /Close Side chat/i }));
  expect(screen.queryByRole('tab', { name: /Side chat/i })).not.toBeInTheDocument();
  expect(screen.getByRole('tab', { name: /Git/ })).toHaveFocus();
});

it('always offers the environment entry without a feature flag, and no Context tab', () => {
  render(
    <WorkspaceTabBar
      selected="git"
      chats={[]}
      threadId="main"
      open
      diffCount={0}
      onSelect={() => {}}
      onAdd={() => 'git'}
      onClose={() => 'git'}
    />,
  );
  expect(screen.getByRole('tab', { name: 'Environment' })).toBeInTheDocument();
  expect(screen.queryByRole('tab', { name: 'Context' })).not.toBeInTheDocument();
  expect(screen.getAllByRole('tab')).toHaveLength(4);
});

it('gives each fixed view an icon for a narrow bar, keeping its label as its name and tooltip', () => {
  render(<WorkspaceTabs />);
  const views = within(screen.getByRole('tablist', { name: 'Workspace views' }));
  for (const name of ['Terminal', 'Files', 'Environment']) {
    const tab = views.getByRole('tab', { name });
    expect(tab).toHaveAttribute('title', name);
    // The bar's container query hides the icon or the words, never the name.
    expect(tab.querySelector('svg.agent-workspace-tab-icon')).toHaveAttribute(
      'aria-hidden',
      'true',
    );
    expect(tab.querySelector('.agent-workspace-tab-label')).toHaveTextContent(name);
  }
  const git = views.getByRole('tab', { name: /^Git/ });
  expect(git).toHaveAttribute('title', 'Git');
  expect(git.querySelector('.agent-workspace-tab-label')).toHaveTextContent(/^Git$/);
  expect(git).toHaveTextContent('3');
  expect(document.querySelector('.agent-workspace-tabs')).toContainElement(
    views.getByRole('tab', { name: 'Files' }),
  );
});

function Bar(props: { fullScreen?: boolean; onToggleFullScreen?: () => void }) {
  return (
    <WorkspaceTabBar
      selected="git"
      chats={[]}
      threadId="main"
      open
      diffCount={0}
      onSelect={() => {}}
      onAdd={() => 'git'}
      onClose={() => 'git'}
      {...props}
    />
  );
}

it('offers full screen where the workspace can take it, and names the way out', () => {
  const toggle = vi.fn();
  const { rerender } = render(<Bar />);
  expect(screen.queryByRole('button', { name: 'Full screen' })).not.toBeInTheDocument();

  rerender(<Bar onToggleFullScreen={toggle} />);
  fireEvent.click(screen.getByRole('button', { name: 'Full screen' }));
  expect(toggle).toHaveBeenCalledOnce();

  rerender(<Bar fullScreen onToggleFullScreen={toggle} />);
  expect(screen.queryByRole('button', { name: 'Full screen' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Exit full screen' })).toHaveAttribute(
    'title',
    'Exit full screen · Esc',
  );
});

describe('in Chinese', () => {
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  afterEach(() => localStorage.clear());

  it('names its views and the way back to the conversation', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <WorkspaceTabBar
          selected="git"
          chats={[]}
          threadId="main"
          open
          diffCount={0}
          onSelect={() => {}}
          onAdd={() => 'git'}
          onClose={() => 'git'}
          onBack={() => {}}
        />
      </LocaleProvider>,
    );

    expect(screen.getByRole('tablist', { name: '工作区视图' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '返回聊天' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '关闭侧边栏' })).toHaveAttribute(
      'title',
      '关闭侧边栏',
    );
  });
});

it('leaves Alt and an arrow to the browser, whose Back and Forward they are', () => {
  render(<WorkspaceTabs />);
  const [git] = screen.getAllByRole('tab');
  git.focus();
  expect(fireEvent.keyDown(git, { key: 'ArrowLeft', altKey: true })).toBe(true);
  expect(fireEvent.keyDown(git, { key: 'ArrowRight', altKey: true })).toBe(true);
  expect(git).toHaveFocus();
  expect(git).toHaveAttribute('aria-selected', 'true');
});
