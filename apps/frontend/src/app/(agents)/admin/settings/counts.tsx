import type { ComponentProps } from 'react';

import type { ConsequenceCount } from '@/components/features/admin/values/ValueReview';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

/** Comes with the first change that it counts for. Until it has counted, Save waits. */
const counted = (name: keyof typeof import('./consequences')) =>
  onDemand<ComponentProps<ConsequenceCount>>(
    async () => (await import('./consequences'))[name],
    (_, waiting) =>
      waiting.retry ? (
        <PartWaiting {...waiting} />
      ) : (
        <span role="status" className="text-secondary">
          Counting…
        </span>
      ),
  );

/** What the review of a change counts before it can be saved, by the name the setting gives it. */
export const COUNTS = {
  provider_links: counted('IssuerConsequence'),
  cloudlab_accounts: counted('CloudLabAccountsMoved'),
  github_tokens: counted('GitHubTokensMoved'),
};
