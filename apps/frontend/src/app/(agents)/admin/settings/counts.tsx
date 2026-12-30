import type { ComponentProps } from 'react';

import type { ConsequenceCount } from '@/components/features/admin/values/ValueReview';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

/** Comes with the first change that it counts for. Until it has counted, Save waits. */
const counted = (importer: () => Promise<ConsequenceCount>) =>
  onDemand<ComponentProps<ConsequenceCount>>(importer, (_, waiting) =>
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
  provider_links: counted(async () => (await import('./IssuerChangeImpact')).IssuerConsequence),
  cloudlab_accounts: counted(
    async () => (await import('./CredentialsMoved')).CloudLabAccountsMoved,
  ),
  github_tokens: counted(async () => (await import('./CredentialsMoved')).GitHubTokensMoved),
};
