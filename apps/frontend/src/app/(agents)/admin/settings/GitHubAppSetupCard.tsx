import type { AgentAdminSettings } from '@/lib/api/adminSettings';
import { GITHUB_APP_SETUP_PATH } from '@/lib/api/adminGitHubApp';

/** The settings tab the card heads, where the GitHub App's fields are. */
export const GITHUB_APP_CATEGORY = 'Integrations';

/**
 * The GitHub App's state, and the way to create it on GitHub without copying
 * a field by hand. The fields below the card still take an App registered by
 * hand.
 *
 * The link is a plain anchor, not a client-side navigation: the setup page
 * posts the manifest to GitHub, which only that page's own policy allows.
 */
export default function GitHubAppSetupCard({ snapshot }: { snapshot: AgentAdminSettings | null }) {
  if (!snapshot) return null;
  const appId = String(snapshot.values.github_app_id ?? '').trim();
  const installUrl = String(snapshot.values.github_app_install_url ?? '').trim();
  const github = snapshot.setup?.groups.find((group) => group.key === 'github');
  const missing = github?.missing.map((field) => field.label) ?? [];
  return (
    <div className="mt-5 rounded-xl border border-border bg-surface-muted p-4">
      <h3 className="text-sm font-semibold">GitHub App</h3>
      {appId ? (
        <p className="mt-1 text-sm text-secondary">
          Uses GitHub App {appId}.
          {installUrl && (
            <>
              {' '}
              <a
                href={installUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="font-medium text-accent underline underline-offset-2"
              >
                Installation page
              </a>
            </>
          )}
        </p>
      ) : (
        <p className="mt-1 text-sm text-secondary">
          Not set up. Users cannot connect GitHub, and agents clone public repositories only.
        </p>
      )}
      {appId && missing.length > 0 && (
        <p className="mt-1 text-sm text-amber-800 dark:text-amber-200">
          Still missing: {missing.join(', ')}.
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <a href={GITHUB_APP_SETUP_PATH} className="ui-button ui-button-primary min-h-11 px-5">
          {appId ? 'Replace the GitHub App' : 'Create the GitHub App'}
        </a>
        <span className="text-xs text-secondary">
          GitHub registers it with the permissions this deployment needs. To use an App you
          registered yourself, fill in the fields below.
        </span>
      </div>
    </div>
  );
}
