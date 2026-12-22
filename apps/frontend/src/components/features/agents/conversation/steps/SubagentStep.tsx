'use client';

import type { StepRowProps } from './StepRow';
import type { SubagentChatRow } from './types';

export type SubagentStepProps = Omit<StepRowProps, 'row' | 'actions'> & { row: SubagentChatRow };

export function SubagentStep(_props: SubagentStepProps) {
  return null;
}
