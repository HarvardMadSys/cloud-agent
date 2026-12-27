'use client';

import type { ReactNode } from 'react';
import { WorkspaceLinkProvider } from '@/components/ui/Markdown';
import { ThreadContextProvider } from '../context/threadContextData';
import { RunUsageProvider } from '../conversation/LedgerUsage';
import { FileRestoresProvider } from '../restore/FileRestoresProvider';
import type { StoredEvent } from '../trajectory/trajectorySteps';
import { ConversationMetricsProvider } from './conversationMetrics';
import { LatestRequestProvider } from './latestRequestContext';
import type { JobDetailPanels } from './useJobDetailPanels';

/** What the conversation page hands everything inside it, each read once for all its readers. */
export function JobDetailProviders({
  panels,
  events,
  eventsLoading,
  eventsFailed,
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
  events: readonly StoredEvent[];
  eventsLoading: boolean;
  eventsFailed: boolean;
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
          <LatestRequestProvider
            events={events}
            jobs={panels.threadJobs}
            loading={eventsLoading}
            failed={eventsFailed}
          >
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
