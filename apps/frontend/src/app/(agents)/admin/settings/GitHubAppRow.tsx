import { ROW_INFO, SETTING_ROW_BOX } from '@/components/features/admin/values/SettingRowsOutline';
import { About } from '@/components/ui/About';
import { buttonClass } from '@/components/ui/Button';
import { GITHUB_APP_SETUP_PATH } from '@/lib/api/adminGitHubApp';

/**
 * The GitHub App and the way to create it. The link is a plain anchor, not a client-side
 * navigation: the setup page posts the manifest to GitHub, which only that page's policy allows.
 */
export function GitHubAppRow({
  textOf,
  missing,
}: {
  /** The saved value of a setting. */
  textOf: (key: string) => string;
  /** The names of what the App still needs. */
  missing: string[];
}) {
  const appId = textOf('github_app_id');
  const installUrl = textOf('github_app_install_url');
  return (
    <div className={`text-sm ${SETTING_ROW_BOX} grid-cols-[minmax(8rem,1fr)_minmax(0,auto)]`}>
      <div className="min-w-0">
        <div className="flex items-center leading-5">
          <span className="font-medium">GitHub App</span>
          <About name="GitHub App" className={ROW_INFO}>
            GitHub registers the App with the permissions this deployment needs. To use one you
            registered yourself, fill in the fields below.
          </About>
        </div>
        {appId ? null : (
          <p className="text-xs leading-4 text-secondary">
            Users cannot connect GitHub, and agents clone public repositories only.
          </p>
        )}
        {appId && missing.length ? (
          <p className="text-xs leading-4 text-status-warning">Missing: {missing.join(', ')}</p>
        ) : null}
      </div>
      <div className="flex min-w-0 items-center justify-end gap-2">
        {appId && installUrl ? (
          <a
            href={installUrl}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`${appId}, installation page`}
            className="ui-link min-w-0 truncate"
          >
            {appId}
          </a>
        ) : (
          <span className={appId ? '' : 'text-muted'}>{appId || 'Not set up'}</span>
        )}
        <a
          href={GITHUB_APP_SETUP_PATH}
          aria-label={appId ? 'Replace the GitHub App' : 'Create the GitHub App'}
          className={`${buttonClass('secondary')} shrink-0`}
        >
          {appId ? 'Replace' : 'Create'}
        </a>
      </div>
    </div>
  );
}
