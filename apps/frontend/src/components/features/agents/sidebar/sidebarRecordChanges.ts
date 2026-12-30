import type { AgentRecordsChange } from '../pushedRecords';

/**
 * How often a conversation's activity alone re-reads the sidebar's lists: every reply a running
 * turn stores is pushed, and activity only reorders rows.
 */
export const SIDEBAR_ACTIVITY_REFRESH_MS = 15_000;

/**
 * Whether pushed records can add, remove or relabel a sidebar row. `seen` holds what each record
 * last showed. A stream gap forgets it: the lists re-read for the gap may show newer values than
 * `seen`.
 */
export function changesSidebarRows(change: AgentRecordsChange, seen: Map<string, string>): boolean {
  if (change.resync) seen.clear();
  let changed = change.resync;
  for (const job of change.jobs) {
    const shown = [
      job.deleted,
      job.thread_id,
      job.state,
      job.conversation_state,
      job.waiting_for_sign_in,
      job.published_pr_url,
    ];
    changed = remember(seen, `job:${job.id}`, shown) || changed;
  }
  for (const thread of change.threads) {
    const shown = [
      thread.deleted,
      thread.title,
      thread.title_source,
      thread.pinned_at,
      thread.archived_at,
      thread.deleted_at,
    ];
    changed = remember(seen, `thread:${thread.id}`, shown) || changed;
  }
  return changed;
}

function remember(seen: Map<string, string>, key: string, shown: unknown[]): boolean {
  const value = JSON.stringify(shown);
  if (seen.get(key) === value) return false;
  seen.set(key, value);
  return true;
}
