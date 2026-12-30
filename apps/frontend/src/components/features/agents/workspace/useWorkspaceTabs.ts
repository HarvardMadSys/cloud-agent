'use client';

import { useRef, useState } from 'react';
import type { AgentJobApi } from '@/lib/api/agents';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { latestJob } from '../conversationJob';
import type { AgentJob } from '../types';

export type WorkspaceTab = 'git' | 'terminal' | 'files' | 'environment' | `side-chat-${string}`;
export interface SideChatTab {
  id: `side-chat-${string}`;
  number: number;
  anchor?: { jobId: string; sandboxId: string };
  reviewPrompt?: string;
}
interface TabsState {
  selected: WorkspaceTab;
  chats: SideChatTab[];
  nextNumber: number;
}

export function sideChatAnchor(
  source: Pick<AgentJob, 'id' | 'threadId' | 'sandboxId'>,
  jobs: AgentJobApi[],
) {
  const rows = jobs.filter((row) => row.thread_id === source.threadId);
  const anchor = latestJob(rows.filter((row) => row.state === 'running')) ?? latestJob(rows);
  return { jobId: anchor?.id ?? source.id, sandboxId: source.sandboxId ?? '' };
}

/**
 * A conversation without a repository opens on Files: its Git view has no repository and usually
 * no changes.
 */
function defaultWorkspaceTab(repo: string | null | undefined): WorkspaceTab {
  return isTemporaryWorkspace(repo) ? 'files' : 'git';
}

function read(key: string, fallback: WorkspaceTab): TabsState {
  const initial: TabsState = { selected: fallback, chats: [], nextNumber: 1 };
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return initial;
    const value = JSON.parse(raw) as TabsState;
    if (
      !Array.isArray(value.chats) ||
      !Number.isSafeInteger(value.nextNumber) ||
      value.nextNumber < 1 ||
      value.chats.some(
        (chat) =>
          !chat ||
          !/^side-chat-[\w-]+$/.test(chat.id) ||
          !Number.isSafeInteger(chat.number) ||
          chat.number < 1 ||
          chat.number >= value.nextNumber ||
          (chat.anchor &&
            (typeof chat.anchor.jobId !== 'string' || typeof chat.anchor.sandboxId !== 'string')) ||
          (chat.reviewPrompt !== undefined &&
            (typeof chat.reviewPrompt !== 'string' || !chat.reviewPrompt.trim() || !chat.anchor)),
      ) ||
      new Set(value.chats.map((chat) => chat.id)).size !== value.chats.length
    )
      return initial;
    if (
      !['git', 'terminal', 'files', 'environment'].includes(value.selected) &&
      !value.chats.some((chat) => chat.id === value.selected)
    )
      value.selected = fallback;
    return value;
  } catch {
    return initial;
  }
}

export function useWorkspaceTabs(
  userId: string | undefined,
  source: AgentJob,
  jobs: AgentJobApi[],
) {
  const key = `agents.workspace.tabs.${encodeURIComponent(userId ?? 'signed-out')}:${encodeURIComponent(source.threadId)}`;
  const fallback = defaultWorkspaceTab(source.repo);
  const [state, setState] = useState(() => read(key, fallback));
  // One event may add a tab and then select it, before the page is drawn again.
  const now = useRef(state);
  function update(change: Partial<TabsState>) {
    now.current = { ...now.current, ...change };
    setState(now.current);
    try {
      sessionStorage.setItem(key, JSON.stringify(now.current));
    } catch {
      // The mounted workspace still works when tab preferences cannot be saved.
    }
  }
  return {
    selected: state.selected,
    chats: state.chats,
    select(selected: WorkspaceTab) {
      update({ selected });
    },
    /** Opens a new side chat, or the one that `kept` names. */
    add(kept?: Omit<SideChatTab, 'number'>) {
      if (kept && now.current.chats.some((chat) => chat.id === kept.id)) {
        update({ selected: kept.id });
        return kept.id;
      }
      const chat: SideChatTab = {
        ...(kept ?? {
          id: `side-chat-${crypto.randomUUID()}`,
          anchor: sideChatAnchor(source, jobs),
        }),
        number: now.current.nextNumber,
      };
      update({
        selected: chat.id,
        chats: [...now.current.chats, chat],
        nextNumber: now.current.nextNumber + 1,
      });
      return chat.id;
    },
    /** Shows the review of this turn. Without one, `prompt` starts it. */
    review(prompt?: string) {
      const existing = now.current.chats.find(
        (chat) => chat.reviewPrompt && chat.anchor?.jobId === source.id,
      );
      if (existing) {
        update({ selected: existing.id });
        return existing.id;
      }
      if (!prompt) return null;
      const chat: SideChatTab = {
        id: `side-chat-${crypto.randomUUID()}`,
        number: now.current.nextNumber,
        anchor: { jobId: source.id, sandboxId: source.sandboxId ?? '' },
        reviewPrompt: prompt,
      };
      update({
        selected: chat.id,
        chats: [...now.current.chats, chat],
        nextNumber: now.current.nextNumber + 1,
      });
      return chat.id;
    },
    close(id: SideChatTab['id']) {
      const index = now.current.chats.findIndex((chat) => chat.id === id);
      const chats = now.current.chats.filter((chat) => chat.id !== id);
      const selected =
        now.current.selected === id
          ? (chats[Math.min(index, chats.length - 1)]?.id ?? fallback)
          : now.current.selected;
      // Closing is only a workspace action: it stops no job and deletes no receipt.
      update({ selected, chats });
      return selected;
    },
  };
}
