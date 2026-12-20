'use client';

import { useState } from 'react';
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
 * The tab a workspace opens on until the reader picks one: Git for a
 * repository, Files for a conversation without one, whose Git view has no
 * repository and usually no changes to show.
 */
function defaultWorkspaceTab(repo: string | null | undefined): WorkspaceTab {
  return isTemporaryWorkspace(repo) ? 'files' : 'git';
}

function read(key: string, fallback: WorkspaceTab): TabsState {
  // A workspace opens on its default tab with no side chat: one is created by the + button.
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
    // An unknown tab falls back to the default one.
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

/** Open tabs belong to this browser window; child sessions remain durable. */
export function useWorkspaceTabs(
  userId: string | undefined,
  source: AgentJob,
  jobs: AgentJobApi[],
) {
  const key = `agents.workspace.tabs.${encodeURIComponent(userId ?? 'signed-out')}:${encodeURIComponent(source.threadId)}`;
  // A conversation keeps its repository, so the default is the same on every read.
  const fallback = defaultWorkspaceTab(source.repo);
  const [stored, setStored] = useState(() => ({ key, state: read(key, fallback) }));
  // Reset before rendering children when navigating to another thread/account.
  if (stored.key !== key) setStored({ key, state: read(key, fallback) });
  const state = stored.key === key ? stored.state : read(key, fallback);
  function update(next: TabsState) {
    setStored({ key, state: next });
    try {
      sessionStorage.setItem(key, JSON.stringify(next));
    } catch {
      // The mounted workspace still works when tab preferences cannot be saved.
    }
  }
  return {
    selected: state.selected,
    chats: state.chats,
    select(selected: WorkspaceTab) {
      update({ ...state, selected });
    },
    add() {
      const chat: SideChatTab = {
        id: `side-chat-${crypto.randomUUID()}`,
        number: state.nextNumber,
        anchor: sideChatAnchor(source, jobs),
      };
      update({
        selected: chat.id,
        chats: [...state.chats, chat],
        nextNumber: state.nextNumber + 1,
      });
      return chat.id;
    },
    review(prompt: string) {
      const existing = state.chats.find(
        (chat) => chat.reviewPrompt && chat.anchor?.jobId === source.id,
      );
      if (existing) {
        update({ ...state, selected: existing.id });
        return existing.id;
      }
      const chat: SideChatTab = {
        id: `side-chat-${crypto.randomUUID()}`,
        number: state.nextNumber,
        anchor: { jobId: source.id, sandboxId: source.sandboxId ?? '' },
        reviewPrompt: prompt,
      };
      update({
        selected: chat.id,
        chats: [...state.chats, chat],
        nextNumber: state.nextNumber + 1,
      });
      return chat.id;
    },
    close(id: SideChatTab['id']) {
      const index = state.chats.findIndex((chat) => chat.id === id);
      const chats = state.chats.filter((chat) => chat.id !== id);
      const selected =
        state.selected === id
          ? (chats[Math.min(index, chats.length - 1)]?.id ?? fallback)
          : state.selected;
      // Do not delete receipts or stop jobs: closing is only a workspace action.
      update({ ...state, selected, chats });
      return selected;
    },
  };
}
