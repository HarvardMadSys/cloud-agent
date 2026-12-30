'use client';

import { useEffect, useState, useSyncExternalStore } from 'react';
import type { AgentJobApi } from '@/lib/api/agents';
import { promptTitle } from '@/lib/cutText';

/**
 * A task being opened: what is known about it before its page has read it. Until then the page
 * draws this (`TaskOpeningView`).
 */
export interface TaskOpening {
  /** The turn the address names. */
  jobId: string;
  title: string;
  repo?: string | null;
  /** The first message of a task just created, drawn as its first bubble. */
  prompt?: string;
  /**
   * Its page shows it at once (`shownTasks`), so the page being left stays until then rather than
   * draw an outline for a moment.
   */
  shown?: boolean;
  /** Any page being left gives way to it at once, not only another task's. */
  ahead?: boolean;
  /** Counts openings, so a page can tell one that began after it mounted. */
  seq: number;
}

/** A move this soon after the last is one of a reader looking for a task, not at one. */
export const QUICK_MOVE_MS = 700;
/** How long such a reader stays on a task before its page reads what it can show later. */
export const QUICK_MOVE_REST_MS = 300;

let current: TaskOpening | null = null;
let seq = 0;
let movedAt = -Infinity;
/** When the task opened last may read what it can show later. */
let restedAt = -Infinity;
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
  const now = Date.now();
  restedAt = now - movedAt < QUICK_MOVE_MS ? now + QUICK_MOVE_REST_MS : now;
  movedAt = now;
  seq += 1;
  publish({ ...opening, seq });
}

/** How much longer `onceRested` waits. */
export function restLeft(): number {
  return Math.max(0, restedAt - Date.now());
}

/**
 * Runs `read` at once, or, on a task opened right after another, once the reader has stayed on it:
 * for what its page shows beside the conversation, or already has a copy of. A page left before
 * then cancels it with the function returned, so clicking through the list reads little of the
 * tasks clicked past.
 */
export function onceRested(read: () => void): () => void {
  const left = restLeft();
  if (left === 0) {
    read();
    return () => {};
  }
  const timer = setTimeout(read, left);
  return () => clearTimeout(timer);
}

/** What a task just created from the text `sent` is called until it has a title. */
export function untilNamed(job: AgentJobApi, sent: string): string {
  return job.title ?? promptTitle(sent);
}

/** The opening of a task just created from the text `sent`, which `firstMessage` also draws. */
export function openCreatedTask(
  job: AgentJobApi,
  sent: string,
  { firstMessage = false }: { firstMessage?: boolean } = {},
): void {
  openTask({
    jobId: job.id,
    title: untilNamed(job, sent),
    repo: job.repo,
    prompt: firstMessage ? sent : undefined,
  });
}

/** The reader stays on a page that is not a task's, so no task is on its way any more. */
export function giveUpTaskOpening(): void {
  if (current) publish(null);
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

/**
 * The task drawn in place of the page at `place`, which is not a task's, until the router has
 * moved: only one opened since that page came.
 */
export function useTaskAhead(place: string, atTask: boolean): TaskOpening | null {
  const opening = useTaskOpening();
  const [arrival, setArrival] = useState({ place, seq: opening?.seq ?? 0 });
  if (arrival.place !== place) setArrival({ place, seq: opening?.seq ?? 0 });
  return !atTask && opening?.ahead && opening.seq > arrival.seq ? opening : null;
}

/** For tests: forget every opening. */
export function resetTaskOpenings(): void {
  seq = 0;
  movedAt = -Infinity;
  restedAt = -Infinity;
  publish(null);
}

/**
 * What a task's page draws in place of its conversation, or null. An opening that began after the
 * page mounted is a move to another task, shown until the address changes. One that began before
 * is the move that led here: it shows until the page has `settled`, and is then forgotten.
 *
 * The reader can also open another task and come back before the page has left. Its read was given
 * up for the other task by then (`leavingFor`), so `reread` starts it again.
 */
export function useShownTaskOpening(
  jobId: string,
  settled: boolean,
  reread: () => void,
): TaskOpening | null {
  const opening = useTaskOpening();
  const [mount] = useState(() => ({ seq, jobId }));
  const later = opening !== null && opening.seq > mount.seq;
  const back = later && opening.jobId === jobId;
  const leaving = later && !back;
  const arrived = back || (opening !== null && !later && opening.jobId === mount.jobId);
  useEffect(() => {
    if (back) reread();
  }, [back, reread]);
  useEffect(() => {
    if (arrived && settled) settleTaskOpening(opening.seq);
  }, [arrived, opening, settled]);
  if (leaving) return opening.shown ? null : opening;
  return arrived && !settled ? opening : null;
}
