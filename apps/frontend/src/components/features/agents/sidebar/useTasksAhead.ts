import { useCallback, useEffect, useRef } from 'react';
import { whenIdle } from '@/lib/whenIdle';
import { useAgentReads } from '../AgentReadProvider';
import type { TasksAhead } from '../tasksAhead';
import type { SidebarConversation } from './useConversationList';

/** Whether the reader asked their browser to use little data. */
function savesData(): boolean {
  const { connection } = navigator as Navigator & { connection?: { saveData?: boolean } };
  return connection?.saveData === true;
}

/**
 * While the task list is shown, reads the conversations at its top ahead whenever the browser is
 * idle (`tasksAhead.ts`), and again those that went on since. Call the function returned when
 * `rows` have changed.
 */
export function useTasksAhead(
  shown: boolean,
  rows: ReadonlyMap<string, SidebarConversation>,
  openKey: string | null,
): () => void {
  const reads = useAgentReads();
  const latest = useRef({ rows, openKey });
  latest.current = { rows, openKey };
  const look = useRef(() => {});
  useEffect(() => {
    if (!shown || savesData()) return undefined;
    let left = false;
    let ahead: TasksAhead | undefined;
    let cancel = () => {};
    const want = () => ahead?.want(latest.current.rows.values(), latest.current.openKey);
    const lookWhenIdle = () => {
      cancel();
      cancel = whenIdle(() => {
        if (ahead) return want();
        import('../tasksAhead').then(
          ({ createTasksAhead }) => {
            if (left) return;
            ahead ??= createTasksAhead(reads);
            want();
          },
          // Without it, each conversation is read as it opens.
          () => undefined,
        );
      });
    };
    look.current = lookWhenIdle;
    lookWhenIdle();
    document.addEventListener('visibilitychange', lookWhenIdle);
    return () => {
      left = true;
      look.current = () => {};
      cancel();
      ahead?.stop();
      document.removeEventListener('visibilitychange', lookWhenIdle);
    };
  }, [reads, shown]);
  useEffect(() => look.current(), [openKey]);
  return useCallback(() => look.current(), []);
}
