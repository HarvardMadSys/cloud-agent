'use client';

import type { ReactNode } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';
import { findSource, subscriptionSources } from './providedModels';
import type { AccountProps } from './TaskAccount';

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

/** Keep the original toolbar where no subscription is offered. */
export function taskAccountLayout(props: AccountProps, project: ReactNode, loading: boolean) {
  const toolbar = 'flex min-w-0 items-center gap-0.5';
  if (!subscriptionSources(props.config).length) {
    return { toolbarClass: `${toolbar} flex-wrap`, modelClass: 'contents', project, footer: null };
  }
  return {
    toolbarClass: toolbar,
    modelClass: 'ui-task-model flex min-w-0 flex-1 items-center justify-end',
    project: null,
    footer: loading ? null : (
      <div className="ui-task-accounts mt-1 flex min-w-0 flex-wrap items-center justify-between gap-x-1">
        <div className="ui-task-project flex min-w-0 max-w-full grow basis-40 items-center gap-0.5 text-secondary">
          {project}
        </div>
        <TaskAccount {...props} />
      </div>
    ),
  };
}
