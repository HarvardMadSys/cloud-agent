import type { SidebarConversation } from './useConversationList';

/** Two timestamps, newest first. A missing or unreadable one counts as time zero. */
function newestFirst(a: string | null | undefined, b: string | null | undefined): number {
  return (Date.parse(b ?? '') || 0) - (Date.parse(a ?? '') || 0);
}

/** Rows by their last activity, newest first. */
export function byRecentActivity(a: SidebarConversation, b: SidebarConversation): number {
  return newestFirst(a.lastActivityAt, b.lastActivityAt);
}

/** Pinned rows first, the newest pin first; then rows by their last activity, newest first. */
export function byPinnedThenRecent(a: SidebarConversation, b: SidebarConversation): number {
  return newestFirst(a.job.pinnedAt, b.job.pinnedAt) || byRecentActivity(a, b);
}
