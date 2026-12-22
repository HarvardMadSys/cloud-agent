// The address of the task page. Native history, because the route's payload is the same for every
// task: router.push would ask the server for it and remount the dynamic [jobId] segment.
import { useLayoutEffect } from 'react';

const pathOf = (jobId: string) => `/${encodeURIComponent(jobId)}`;

/**
 * The conversation of each turn the page moved to within one, named by the turn the page first
 * opened it on. The address alone does not say whether two turns belong together.
 */
const conversations = new Map<string, string>();

/**
 * What the page at the address `jobId` shows: the same for every turn it moved to in place, and
 * another for each other task.
 */
export function conversationAt(jobId: string): string {
  return conversations.get(jobId) ?? jobId;
}

/**
 * Put another turn of the conversation showing the turn `from` in the page's address, keeping the
 * query and fragment. Replaced, not added: an address naming an earlier turn moves on to the
 * newest, so Back would only step to a turn the page leaves again. Once the address has moved to
 * another task, it is left alone.
 */
export function showTurn(jobId: string, from: string): void {
  const { pathname, search, hash } = window.location;
  const path = pathOf(jobId);
  const conversation = conversationAt(from);
  if (pathname === path) return;
  if (conversationAt(decodeURIComponent(pathname.slice(1))) !== conversation) return;
  conversations.set(jobId, conversation);
  window.history.replaceState(null, '', `${path}${search}${hash}`);
}

let taskPages = 0;

/** Called by the task page: while it is on screen, `showTask` moves its address. */
export function useTaskPageAddress(): void {
  useLayoutEffect(() => {
    taskPages += 1;
    return () => {
      taskPages -= 1;
    };
  }, []);
}

export function onTaskPage(): boolean {
  return taskPages > 0;
}

/**
 * Move the task page on screen to another task, as a link to it would. Only from the task page:
 * any other page needs the route.
 */
export function showTask(jobId: string): void {
  const { pathname, search, hash } = window.location;
  const path = pathOf(jobId);
  if (`${pathname}${search}${hash}` !== path) window.history.pushState(null, '', path);
}
