export const SETTINGS_PATHS = {
  profile: '/settings/my-settings',
  account: '/settings/account',
  models: '/settings/models',
  memory: '/settings/memory',
  shortcuts: '/settings/keyboard-shortcuts',
  usage: '/settings/usage',
  plugins: '/settings/plugins',
  integrations: '/settings/integrations',
  ssh: '/settings/ssh-connections',
  environments: '/settings/environments',
  teams: '/settings/teams',
  help: '/settings/getting-started',
} as const;

/** The anchor of the owner's own connections section on the Models page. */
export const MODEL_CONNECTIONS_ANCHOR = '#settings-connections';

/**
 * Where a link that means "set up your own connection" goes. The anchor opens
 * the section, which is folded where the deployment provides models.
 */
export const MODEL_CONNECTIONS_HREF = `${SETTINGS_PATHS.models}${MODEL_CONNECTIONS_ANCHOR}`;

/**
 * The anchor of the new models on the Models page: it opens the connections
 * section, and once the offers are read the page scrolls to the first
 * connection's offered models (`useNewModelsLanding`).
 */
export const NEW_MODELS_ANCHOR = '#settings-new-models';

/** Where the composer's new-models line sends the owner to add them in Settings. */
export const NEW_MODELS_HREF = `${SETTINGS_PATHS.models}${NEW_MODELS_ANCHOR}`;

/**
 * What such a link says to a Models page that is already drawn. Followed
 * there, it changes the fragment and nothing else: the page does not remount,
 * and the router's `pushState` fires no `hashchange`, so the address alone
 * would leave a folded section folded.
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
    /^\/(?!settings$|connected$|archived$|admin$|login$|setup$)[a-zA-Z0-9_-]+$/.test(pathname)
  );
}
