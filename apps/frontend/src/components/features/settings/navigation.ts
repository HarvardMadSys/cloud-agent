export const SETTINGS_PATHS = {
  profile: '/settings/my-settings',
  account: '/settings/account',
  models: '/settings/models',
  memory: '/settings/memory',
  shortcuts: '/settings/keyboard-shortcuts',
  plugins: '/settings/plugins',
  integrations: '/settings/integrations',
  ssh: '/settings/ssh-connections',
  environments: '/settings/environments',
  teams: '/settings/teams',
  help: '/settings/getting-started',
} as const;

/** The account's own usage: figures to read, so a page beside My settings and not one of its. */
export const USAGE_PATH = '/usage';

export const SUBSCRIPTIONS_ANCHOR = '#settings-subscriptions';
export const SUBSCRIPTIONS_HREF = `${SETTINGS_PATHS.models}${SUBSCRIPTIONS_ANCHOR}`;

export const MODEL_CONNECTIONS_ANCHOR = '#settings-connections';

/** Where a link that means "set up your own connection" goes; the anchor also opens the section. */
export const MODEL_CONNECTIONS_HREF = `${SETTINGS_PATHS.models}${MODEL_CONNECTIONS_ANCHOR}`;

/**
 * Opens the connections section and scrolls to the first offered models (`useNewModelsLanding`).
 */
export const NEW_MODELS_ANCHOR = '#settings-new-models';

export const NEW_MODELS_HREF = `${SETTINGS_PATHS.models}${NEW_MODELS_ANCHOR}`;

/**
 * Tells an already drawn Models page to open the section: the router's `pushState` fires no
 * `hashchange` and remounts nothing.
 */
export const MODEL_CONNECTIONS_REQUESTED = 'settings.model-connections.requested';

export function requestModelConnections() {
  window.dispatchEvent(new Event(MODEL_CONNECTIONS_REQUESTED));
}

export function isSettingsPath(pathname: string): boolean {
  return pathname === '/settings' || pathname.startsWith('/settings/');
}

/** Only chat routes may become the return destination, never an auth/admin page. */
export function isChatPath(pathname: string): boolean {
  return (
    pathname === '/' ||
    /^\/(?!settings$|connected$|archived$|usage$|admin$|login$|setup$)[a-zA-Z0-9_-]+$/.test(
      pathname,
    )
  );
}
