'use client';

import type { ReactNode } from 'react';
import type { LiveTool } from '../../trajectory/agentLiveStatus';
import type { InspectEvent, StepChatRow } from './types';

export interface StepRowProps {
  row: StepChatRow;
  /** Open unless the reader closed it: the Detailed level. */
  openByDefault: boolean;
  jobId: string;
  onInspectEvent?: InspectEvent;
  /** The running call, when it is this row's. */
  liveTool?: LiveTool;
  /** Drawn after the row's own words, outside its toggle. */
  actions?: ReactNode;
}

export function StepRow(_props: StepRowProps) {
  return null;
}
