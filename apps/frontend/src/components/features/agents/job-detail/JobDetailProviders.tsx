'use client';

import type { ReactNode } from 'react';
import { WorkspaceLinkProvider } from '@/components/ui/Markdown';
import { ThreadContextProvider } from '../context/threadContextData';
import { RunUsageProvider } from '../conversation/LedgerUsage';
import type { StoredEvent } from '../trajectory/trajectorySteps';
import { ConversationMetricsProvider } from './conversationMetrics';
import { LatestRequestProvider } from './latestRequestContext';
import type { JobDetailPanels } from './useJobDetailPanels';

/**
 * What the conversation page hands everything inside it: transcript links
 * open workspace files, one read of the conversation's context serves the
 * main Context view, which `/context` opens, the status line on the composer
 * gets the conversation's elapsed time and tool-call count, which the
 * Trajectory's time breakdown shares, one read of the shown turn's usage
 * serves Chat's note under its reply and the Context view's token line, and
 * the latest request in the page's events serves the header's context meter and
 * the composer's context line.
 */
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
  /** The conversation's stored events. */
  events: readonly StoredEvent[];
  /** The page is still reading them. */
  eventsLoading: boolean;
  /** Its last read of them failed. */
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
            threadId={panels.job.threadId}
            events={events}
            jobs={panels.threadJobs}
            loading={eventsLoading}
            failed={eventsFailed}
          >
            <RunUsageProvider job={panels.job}>{children}</RunUsageProvider>
          </LatestRequestProvider>
        </ConversationMetricsProvider>
      </ThreadContextProvider>
    </WorkspaceLinkProvider>
  );
}
