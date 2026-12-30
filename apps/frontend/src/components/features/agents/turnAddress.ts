// The address of the task page. Native history, because the route's payload is the same for every
// task: router.push would ask the server for it and remount the dynamic [jobId] segment.
import { useLayoutEffect } from 'react';

export const taskPath = (jobId: string) => `/${encodeURIComponent(jobId)}`;

/**
 * The conversation of each turn the page moved to within one, named by the turn the page first
 * opened it on. The address alone does not say whether two turns belong together.
 */
const conversations = new Map<string, string>();

/** The turn in the page's address. */
const addressed = () => decodeURIComponent(window.location.pathname.slice(1));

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
  const { search, hash } = window.location;
  const conversation = conversationAt(from);
  if (addressed() === jobId || conversationAt(addressed()) !== conversation) return;
  conversations.set(jobId, conversation);
  window.history.replaceState(null, '', `${taskPath(jobId)}${search}${hash}`);
}

let taskPages = 0;

/**
 * Called by the shell with whether the router is at the task route: while it is, `showTask` moves
 * the address. It stays there under the outline of a section on its way, which hides the page.
 */
export function useTaskPageAddress(atTask: boolean): void {
  useLayoutEffect(() => {
    if (!atTask) return undefined;
    taskPages += 1;
    return () => {
      taskPages -= 1;
    };
  }, [atTask]);
}

export function onTaskPage(): boolean {
  return taskPages > 0;
}

/** The conversation the task page has read, and the turn it is at. */
let onPage: { threadId: string; jobId: string } | null = null;

/** Called by the task page, for `showTurnOnPage`. */
export function useConversationOnPage(threadId: string | undefined, jobId: string): void {
  useLayoutEffect(() => {
    if (threadId === undefined) return undefined;
    const mine = { threadId, jobId };
    onPage = mine;
    return () => {
      if (onPage === mine) onPage = null;
    };
  }, [threadId, jobId]);
}

/**
 * If the task page is at another turn of the conversation `threadId`, move it to the turn `jobId`
 * as `showTurn` does, and say so.
 */
export function showTurnOnPage(jobId: string, threadId: string | undefined): boolean {
  if (!onTaskPage() || addressed() === jobId) return false;
  if (onPage && onPage.threadId === threadId)
    conversations.set(jobId, conversationAt(onPage.jobId));
  if (conversationAt(addressed()) !== conversationAt(jobId)) return false;
  showTurn(jobId, addressed());
  return true;
}

/**
 * Move the task page on screen to another task, as a link to it would. Only from the task page:
 * any other page needs the route. Not called directly: a move to a task goes through
 * `taskMove.tsx`.
 *
 * At the task already in the address nothing moves, but the history is still written: the router
 * then gives up a page it was on its way to, as it does for any later navigation.
 */
export function showTask(jobId: string): void {
  const { pathname, search, hash } = window.location;
  const path = taskPath(jobId);
  if (`${pathname}${search}${hash}` === path) window.history.replaceState(null, '', path);
  else window.history.pushState(null, '', path);
}
