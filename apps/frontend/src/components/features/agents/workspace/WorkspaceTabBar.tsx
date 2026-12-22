'use client';

import { useEffect, useState } from 'react';
import { useT } from '@/components/providers';
import {
  SLIDING_INDICATOR,
  SLIDING_STRIP,
  useSlidingIndicator,
} from '@/components/ui/useSlidingIndicator';
import { useChangeCount } from './changeCount';
import type { SideChatTab, WorkspaceTab } from './useWorkspaceTabs';

/** Fill the window with the workspace, or give the page back: the corners out, or in. */
function FullScreenButton({ fullScreen, onToggle }: { fullScreen: boolean; onToggle: () => void }) {
  const t = useT();
  return (
    <button
      type="button"
      aria-label={t(fullScreen ? 'workspace.exitFullScreen' : 'workspace.fullScreen')}
      title={t(fullScreen ? 'workspace.exitFullScreenTitle' : 'workspace.fullScreen')}
      onClick={onToggle}
      className="ui-icon-button ui-button-ghost h-9 w-9 shrink-0"
    >
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path
          d={
            fullScreen
              ? 'M9 4v5H4m11-5v5h5M9 20v-5H4m11 5v-5h5'
              : 'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5'
          }
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </button>
  );
}

type FixedTab = 'git' | 'terminal' | 'files' | 'environment';

// One outline glyph per fixed view, drawn on a 24-unit grid like the bar's buttons.
const TAB_GLYPHS: Record<FixedTab, string[]> = {
  git: [
    'M6 3.5v11',
    'M6 20.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z',
    'M18 8.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z',
    'M18 8.5a9 9 0 0 1-9 9',
  ],
  terminal: [
    'M3.5 6a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V6Z',
    'm7 9 3 3-3 3m5 0h4',
  ],
  files: ['M3 7a2 2 0 0 1 2-2h3.6l2 2H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z'],
  environment: ['m12 3 8 4.5v9L12 21l-8-4.5v-9L12 3Z', 'm4 7.5 8 4.5 8-4.5', 'M12 12v9'],
};

/** A fixed view's glyph. It stands in for the label when the bar is too narrow for words. */
function TabIcon({ tab }: { tab: FixedTab }) {
  return (
    <svg
      aria-hidden="true"
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="agent-workspace-tab-icon shrink-0"
    >
      {TAB_GLYPHS[tab].map((d) => (
        <path key={d} d={d} />
      ))}
    </svg>
  );
}

export function WorkspaceTabBar({
  selected,
  chats,
  diffCount,
  onSelect,
  onAdd,
  onClose,
  onBack,
  fullScreen = false,
  onToggleFullScreen,
}: {
  selected: WorkspaceTab;
  chats: SideChatTab[];
  diffCount: number;
  onSelect: (tab: WorkspaceTab) => void;
  onAdd: () => WorkspaceTab;
  onClose: (id: SideChatTab['id']) => WorkspaceTab;
  onBack?: () => void;
  fullScreen?: boolean;
  onToggleFullScreen?: () => void;
}) {
  const t = useT();
  const [focusTab, setFocusTab] = useState<WorkspaceTab | null>(null);
  const diffLabel = useChangeCount(diffCount).label;
  const tabs: { key: WorkspaceTab; label: string; fixed?: FixedTab; chat?: SideChatTab }[] = [
    { key: 'git', label: 'Git', fixed: 'git' },
    { key: 'terminal', label: t('jobPage.terminal'), fixed: 'terminal' },
    { key: 'files', label: t('jobPage.files'), fixed: 'files' },
    { key: 'environment', label: t('environment.title'), fixed: 'environment' },
    ...chats.map((chat) => {
      const label = t(chat.reviewPrompt ? 'review.tab' : 'sideChat.tab');
      return {
        key: chat.id,
        label: chat.number === 1 ? label : `${label} ${chat.number}`,
        chat,
      };
    }),
  ];
  // One rule slides under the tabs (`useSlidingIndicator`). The tabs' number,
  // labels and the Git count move a tab without resizing the one selected.
  const rule = useSlidingIndicator<HTMLElement>(
    selected,
    `${tabs.map((tab) => tab.label).join('\n')}\n${diffCount ? diffLabel : ''}`,
  );
  useEffect(() => {
    if (!focusTab) return;
    const tab = document.getElementById(`workspace-tab-${focusTab}`);
    tab?.focus();
    tab?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    setFocusTab(null);
  }, [focusTab]);
  return (
    // A container: below its width for words, the fixed views show as icons (globals.css).
    <div className="agent-workspace-tabs relative z-10 flex shrink-0 flex-col border-b border-border bg-surface text-[13px] font-medium">
      <div className="flex min-w-0 px-2 sm:px-3">
        <nav
          aria-label={t('workspaceTabs.views')}
          role="tablist"
          ref={rule.strip}
          className={`flex min-w-0 flex-1 gap-1 overflow-x-auto ${SLIDING_STRIP}`}
        >
          {tabs.map((tab, index) => (
            <div
              key={tab.key}
              data-side-chat-id={tab.chat?.id}
              className="flex shrink-0 items-center"
            >
              <button
                id={`workspace-tab-${tab.key}`}
                type="button"
                role="tab"
                aria-controls={`workspace-panel-${tab.key}`}
                aria-selected={selected === tab.key}
                tabIndex={selected === tab.key ? 0 : -1}
                onClick={() => onSelect(tab.key)}
                onKeyDown={(event) => {
                  const target =
                    event.key === 'ArrowRight'
                      ? (index + 1) % tabs.length
                      : event.key === 'ArrowLeft'
                        ? (index + tabs.length - 1) % tabs.length
                        : event.key === 'Home'
                          ? 0
                          : event.key === 'End'
                            ? tabs.length - 1
                            : null;
                  if (target !== null) {
                    event.preventDefault();
                    onSelect(tabs[target].key);
                    setFocusTab(tabs[target].key);
                  }
                }}
                // Named by its label, which a narrow bar keeps for screen readers
                // and this tooltip while it shows only the icon.
                title={tab.fixed ? tab.label : undefined}
                className={`ui-tab relative inline-flex min-h-11 items-center py-3 group-data-[sliding]/strip:aria-selected:border-b-transparent ${tab.fixed ? 'agent-workspace-tab' : 'pl-3 pr-1'}`}
              >
                {tab.fixed ? (
                  <>
                    <TabIcon tab={tab.fixed} />
                    <span className="agent-workspace-tab-label">{tab.label}</span>
                  </>
                ) : (
                  tab.label
                )}
                {tab.key === 'git' && diffCount ? (
                  <span className="ml-1.5 rounded bg-surface-muted px-1.5 py-0.5 text-[12px] text-secondary">
                    {diffLabel}
                  </span>
                ) : null}
              </button>
              {tab.chat ? (
                <button
                  type="button"
                  aria-label={t('sideChat.close', { name: tab.label })}
                  title={t('sideChat.close', { name: tab.label })}
                  onClick={() => setFocusTab(onClose(tab.chat!.id))}
                  className="ui-icon-button ui-button-ghost mr-1 h-9 w-9 shrink-0 p-2"
                >
                  <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                    <path
                      d="m4 4 8 8m0-8-8 8"
                      stroke="currentColor"
                      strokeWidth="1.5"
                      strokeLinecap="round"
                    />
                  </svg>
                </button>
              ) : null}
            </div>
          ))}
          {/* In the strip that scrolls, so it scrolls with the tabs; 2px up
              from the tab's bottom edge, over the tab's own border. */}
          <span
            ref={rule.indicator}
            aria-hidden="true"
            className={`${SLIDING_INDICATOR} -mt-0.5 h-0.5 bg-accent`}
          />
        </nav>
        <div className="flex shrink-0 items-center pl-1">
          <button
            type="button"
            aria-label={t('sideChat.new')}
            title={t('sideChat.new')}
            onClick={() => setFocusTab(onAdd())}
            className="ui-icon-button ui-button-ghost h-9 w-9 shrink-0"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
              <path
                d="M8 2v12M2 8h12"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
              />
            </svg>
          </button>
          {onToggleFullScreen ? (
            <FullScreenButton fullScreen={fullScreen} onToggle={onToggleFullScreen} />
          ) : null}
          {onBack ? (
            <button
              type="button"
              aria-label={t('workspaceTabs.close')}
              title={t('workspaceTabs.close')}
              onClick={onBack}
              className="ui-icon-button ui-button-ghost h-9 w-9 shrink-0"
            >
              <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path
                  d="m4 4 8 8m0-8-8 8"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  strokeLinecap="round"
                />
              </svg>
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
