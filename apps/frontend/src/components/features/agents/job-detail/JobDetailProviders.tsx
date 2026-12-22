'use client';

import type { ReactNode } from 'react';
import { WorkspaceLinkProvider } from '@/components/ui/Markdown';
import { ThreadContextProvider } from '../context/threadContextData';
import { RunUsageProvider } from '../conversation/LedgerUsage';
import { ConversationMetricsProvider } from './conversationMetrics';
import type { JobDetailPanels } from './useJobDetailPanels';

/**
 * What the conversation page hands everything inside it: transcript links
 * open workspace files, one read of the conversation's context serves the
 * main Context view, which `/context` opens, the status line on the composer
 * gets the conversation's elapsed time and tool-call count, which the
 * Trajectory's time breakdown shares, and one read of the shown turn's usage
 * serves Chat's note under its reply and the Context view's token line.
 */
export function JobDetailProviders({
  panels,
  children,
}: {
  panels: Pick<
    JobDetailPanels,
    | 'job'
    | 'openWorkspaceFile'
    | 'openContextView'
    | 'threadJobs'
    | 'getTrajectorySteps'
    | 'trajectorySteps'
    | 'trajectoryBuilt'
  >;
  children: ReactNode;
}) {
  return (
    <WorkspaceLinkProvider onOpenFile={panels.openWorkspaceFile}>
      <ThreadContextProvider job={panels.job} onOpen={panels.openContextView}>
        <ConversationMetricsProvider
          job={panels.job}
          jobs={panels.threadJobs}
          getSteps={panels.getTrajectorySteps}
          builtSteps={panels.trajectoryBuilt ? panels.trajectorySteps : null}
        >
          <RunUsageProvider job={panels.job}>{children}</RunUsageProvider>
        </ConversationMetricsProvider>
      </ThreadContextProvider>
    </WorkspaceLinkProvider>
  );
}
