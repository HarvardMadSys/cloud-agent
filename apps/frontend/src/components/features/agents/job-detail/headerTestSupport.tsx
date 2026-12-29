import { createRef, type ComponentProps } from 'react';
import { vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { RunState } from '../runState';
import type { AgentJob } from '../types';
import { JobDetailHeader } from './JobDetailHeader';
import type { JobDetailPanels } from './useJobDetailPanels';

// The parts of the panels the header reads; the rest is unused here.
export function panelsOn(tab: JobDetailPanels['tab'], wideLayout = true) {
  return {
    tab,
    setTab: vi.fn(),
    openWorkspace: vi.fn(),
    openPart: vi.fn(),
    addSideChat: vi.fn(() => 'side-chat-new'),
    closeSideChat: vi.fn(),
    workspaceOpen: false,
    workspaceTab: 'git',
    workspaceTabs: { chats: [] },
    toggleWorkspace: vi.fn(),
    workspaceShortcut: null,
    wideLayout,
  } as unknown as JobDetailPanels;
}

/** A queued first turn, so the header offers Stop, with one changed file. */
export const job: AgentJob = {
  id: 'job-a',
  threadId: 'thread-a',
  title: 'Fix the issue',
  repo: 'owner/repository',
  state: 'queued',
  conversationState: 'queued',
  archivedAt: null,
  baseSha: 'abcdef1',
  branch: 'agent/task',
  runtime: 'claude-code',
  model: 'qwen-test',
  attempts: [],
  turnNo: 1,
  events: [],
  diffFiles: ['src/app.ts'],
};

export interface Lists {
  wideLayout?: boolean;
  subagent?: JobDetailPanels['subagent'];
  activity?: Partial<ComponentProps<typeof JobDetailHeader>['activity']>;
  subagentPane?: { count: number };
  sending?: boolean;
  panels?: Partial<JobDetailPanels>;
  props?: Partial<ComponentProps<typeof JobDetailHeader>>;
}

export function header(
  title = 'Fix the issue',
  shown: AgentJob = job,
  run: RunState = 'queued',
  tab: JobDetailPanels['tab'] = 'chat',
  stopping = false,
  onStop: () => void = vi.fn(),
  lists: Lists = {},
) {
  return (
    <LocaleProvider>
      <JobDetailHeader
        userId="me"
        panels={{
          ...panelsOn(tab, lists.wideLayout),
          subagent: lists.subagent ?? null,
          ...lists.panels,
        }}
        job={shown}
        title={title}
        forkBlocked="fork.blocked.workspace"
        making={null}
        onFork={vi.fn()}
        onRename={vi.fn()}
        presentation={{ mode: 'standard', defaultMode: 'standard', taskOnly: false }}
        onPresentationChange={vi.fn()}
        activity={{
          hasTodos: true,
          // The to-dos' toggle shows on Chat, with or without to-dos.
          todosShown: tab === 'chat',
          hasSubagents: false,
          todosDone: 0,
          todosTotal: 1,
          subagentCount: 0,
          shownKind: null,
          toggleActivity: vi.fn(),
          ...lists.activity,
        }}
        activityToggleRef={createRef()}
        subagentPane={{ count: 2, visible: false, toggle: vi.fn(), ...lists.subagentPane }}
        run={run}
        sending={lists.sending ?? false}
        stopping={stopping}
        onStop={onStop}
        {...lists.props}
      />
    </LocaleProvider>
  );
}
