'use client';

import { useEffect, useState, useSyncExternalStore } from 'react';
import type { AgentJobApi } from '@/lib/api/agents';

/**
 * A task being opened: what is known about it before its page has read it.
 *
 * Opening a task from the sidebar, or after Run, is a navigation to its
 * address, and the page on screen stays until the route's own request has
 * answered and the new page has read the conversation. Meanwhile the page
 * draws this instead (`TaskOpeningView`): the task's title, which the sidebar
 * row or the created turn already has, and, for a task just created, the
 * message that started it.
 */
export interface TaskOpening {
  /** The turn the address names. */
  jobId: string;
  title: string;
  repo?: string | null;
  /** The first message of a task just created, drawn as its first bubble. */
  prompt?: string;
  /** Counts openings, so a page can tell one that began after it mounted. */
  seq: number;
}

let current: TaskOpening | null = null;
let seq = 0;
const listeners = new Set<() => void>();

function publish(next: TaskOpening | null): void {
  current = next;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Say that the page is about to move to the task `opening` names. */
export function openTask(opening: Omit<TaskOpening, 'seq'>): void {
  seq += 1;
  publish({ ...opening, seq });
}

/**
 * The opening of a task its creation just answered with, created from the
 * text `sent`. Until the task has a title of its own it is named, as its page
 * names it, by the first line of that text, which `firstMessage` also draws.
 */
export function openCreatedTask(
  job: AgentJobApi,
  sent: string,
  { firstMessage = false }: { firstMessage?: boolean } = {},
): void {
  openTask({
    jobId: job.id,
    title: job.title ?? sent.split('\n')[0].slice(0, 80),
    repo: job.repo,
    prompt: firstMessage ? sent : undefined,
  });
}

/** The number of the newest opening, for `leavingFor`. */
export function taskOpeningSeq(): number {
  return seq;
}

/**
 * Whether the page showing `jobId` is being left: an opening that began after
 * `since` (`taskOpeningSeq` when the page's read started) names another task.
 * `useShownTaskOpening` says the same to what the page draws; this is for code
 * outside rendering that should not start work for a page nobody will see.
 */
export function leavingFor(jobId: string, since: number): boolean {
  return current !== null && current.seq > since && current.jobId !== jobId;
}

/** Forget the opening numbered `which`, once its page has read the task. */
export function settleTaskOpening(which: number): void {
  if (current?.seq === which) publish(null);
}

/** The task being opened, from `openTask` until its page has read it, or null. */
export function useTaskOpening(): TaskOpening | null {
  return useSyncExternalStore(
    subscribe,
    () => current,
    () => null,
  );
}

/** For tests: forget every opening. */
export function resetTaskOpenings(): void {
  seq = 0;
  publish(null);
}

/**
 * What a task's page draws in place of its conversation, or null.
 *
 * Two openings concern a page. One that began after it mounted is a move to
 * another task: the page shows that task's opening until the route changes,
 * rather than leave the previous task on screen and in reach. One that began
 * before is the move that led here, when it names the turn the page opened
 * on: it shows until the page has `settled` (its conversation was read, or
 * failed to be), and is then forgotten.
 *
 * A page mounts afresh for each task it opens (`turnAddress.ts`), so the
 * opening counter at mount tells the two apart.
 */
export function useShownTaskOpening(jobId: string, settled: boolean): TaskOpening | null {
  const opening = useTaskOpening();
  const [mount] = useState(() => ({ seq, jobId }));
  const leaving = opening !== null && opening.seq > mount.seq;
  const arrived = opening !== null && !leaving && opening.jobId === mount.jobId;
  useEffect(() => {
    if (arrived && settled) settleTaskOpening(opening.seq);
  }, [arrived, opening, settled]);
  if (leaving) return opening;
  return arrived && !settled ? opening : null;
}
