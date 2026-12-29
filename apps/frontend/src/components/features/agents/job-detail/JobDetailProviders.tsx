'use client';

import type { ReactNode } from 'react';
import { WorkspaceLinkProvider } from '@/components/ui/Markdown';
import type { Trajectory } from '@/lib/trajectory/trajectory';
import { ThreadContextProvider } from '../context/threadContextData';
import { RunUsageProvider } from '../conversation/LedgerUsage';
import { FileRestoresProvider } from '../restore/FileRestoresProvider';
import { ConversationMetricsProvider } from './conversationMetrics';
import { LatestRequestProvider } from './latestRequestContext';
import type { JobDetailPanels } from './useJobDetailPanels';

/** What the conversation page hands everything inside it, each read once for all its readers. */
export function JobDetailProviders({
  panels,
  trajectory,
  loading,
  failed,
  children,
}: {
  panels: Pick<
    JobDetailPanels,
    'job' | 'openWorkspaceFile' | 'openContextView' | 'threadJobs' | 'getTrajectorySteps'
  >;
  trajectory: Trajectory;
  /** The trajectory is still being read, or could not all be read. */
  loading: boolean;
  failed: boolean;
  children: ReactNode;
}) {
  return (
    <WorkspaceLinkProvider onOpenFile={panels.openWorkspaceFile}>
      <ThreadContextProvider job={panels.job} onOpen={panels.openContextView}>
        <ConversationMetricsProvider
          jobs={panels.threadJobs}
          trajectory={trajectory}
          getSteps={panels.getTrajectorySteps}
        >
          <LatestRequestProvider jobs={panels.threadJobs} {...{ trajectory, loading, failed }}>
            <RunUsageProvider job={panels.job}>
              <FileRestoresProvider job={panels.job} threadJobs={panels.threadJobs}>
                {children}
              </FileRestoresProvider>
            </RunUsageProvider>
          </LatestRequestProvider>
        </ConversationMetricsProvider>
      </ThreadContextProvider>
    </WorkspaceLinkProvider>
  );
}
