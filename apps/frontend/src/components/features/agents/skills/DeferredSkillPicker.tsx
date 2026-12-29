'use client';

import type { ComponentProps } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';
import { SkillSelectionFrame } from './SkillSelectionFrame';

type Props = ComponentProps<typeof import('./SkillPicker').SkillSelectionDialog>;

/** The Skills dialog of a message. While its code downloads it is the same one, still loading. */
export const SkillSelectionDialog = onDemand<Props>(
  async () => (await import('./SkillPicker')).SkillSelectionDialog,
  ({ onClose, returnFocus }, waiting) => (
    <SkillSelectionFrame
      standIn
      phase={waiting.retry ? 'error' : 'loading'}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <PartWaiting {...waiting} />
    </SkillSelectionFrame>
  ),
);
