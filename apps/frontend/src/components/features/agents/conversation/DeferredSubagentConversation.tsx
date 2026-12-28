'use client';

import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, type Waiting } from '@/lib/onDemand';

type Props = ComponentProps<typeof import('./SubagentConversation').SubagentConversation>;

function WaitingConversation({ onBack, waiting }: { onBack: () => void; waiting: Waiting }) {
  return (
    <div className="flex-1 text-sm text-secondary">
      <button type="button" onClick={onBack} className="ui-focus-ring mb-3 rounded text-xs ui-link">
        {useT()('subagent.back')}
      </button>
      <PartWaiting {...waiting} />
    </div>
  );
}

/** A subagent's conversation, which the reader opens from Chat (`usePreloadedViews`). */
export const DeferredSubagentConversation = onDemand<Props>(
  () => import('./SubagentConversation').then((module) => module.SubagentConversation),
  ({ onBack }, waiting) => <WaitingConversation {...{ onBack, waiting }} />,
);
