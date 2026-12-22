'use client';

import type { ReactNode } from 'react';
import type { LiveStatus } from '../LiveAgentStatus';
import type { WorkStretchBlock } from './types';

export interface WorkStretchProps {
  stretch: WorkStretchBlock;
  /** The turn ended as it should, so its failed calls were recovered from. */
  completed: boolean;
  /** What the running agent does now, while the stretch is the live turn's last block. */
  status?: LiveStatus | null;
  /** The stretch's rows as Standard draws them. Called only while it is open. */
  children: () => ReactNode;
}

export function WorkStretch(_props: WorkStretchProps) {
  return null;
}
