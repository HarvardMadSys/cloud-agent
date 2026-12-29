import { CloudLabAccountsMoved, GitHubTokensMoved } from './CredentialsMoved';
import { IssuerConsequence } from './IssuerChangeImpact';

/** What the review of a change counts before it can be saved, by the name the setting gives it. */
export const COUNTS = {
  provider_links: IssuerConsequence,
  cloudlab_accounts: CloudLabAccountsMoved,
  github_tokens: GitHubTokensMoved,
};
