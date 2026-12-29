'use client';

import { useRef, type ReactNode } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';
import { ComposerFrame } from './composerFrame';
import {
  findSource,
  subscriptionSources,
} from '@/components/features/agents/models/providedModels';
import type { AccountProps } from './TaskAccount';
import { TASK_ROW, TaskRowOutline } from './taskBox';

// Only deployments offering a subscription need this control. Keep the billing source visible
// while the menu loads, and offer a retry if the download fails.
const TaskAccount = onDemand<AccountProps>(
  () => import('./TaskAccount').then((module) => module.TaskAccount),
  ({ config, modes, model }, waiting) => (
    <div id={modes.hintId} className="ml-auto min-w-0 truncate px-2 text-[13px] text-secondary">
      {modes.plan?.name ?? findSource(config, model.choice.connectionId)?.name}
      {waiting.failed ? <PartWaiting {...waiting} /> : null}
    </div>
  ),
);

/**
 * The row under New task's box: the project and its branch, and the account the task uses where a
 * subscription is offered. The project's popovers open under this row, not over it.
 */
export function TaskRow({
  loading,
  project,
  ...account
}: AccountProps & { loading: boolean; project: ReactNode }) {
  const row = useRef<HTMLDivElement>(null);
  if (loading) return <TaskRowOutline />;
  return (
    <div ref={row} className={TASK_ROW}>
      <ComposerFrame.Provider value={row}>
        <div className="ui-task-project flex min-w-0 max-w-full grow basis-40 items-center gap-0.5 text-secondary">
          {project}
        </div>
      </ComposerFrame.Provider>
      {subscriptionSources(account.config).length ? <TaskAccount {...account} /> : null}
    </div>
  );
}
