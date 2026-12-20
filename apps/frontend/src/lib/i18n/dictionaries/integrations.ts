// Settings → Integrations: the source-control providers an owner connects,
// what state each is in, and connecting, managing and disconnecting them; and
// `/connected`, where a provider's authorization comes back.
// Provider names (GitHub, GitLab) are product names, the same in every
// language.

export const integrationsEn = {
  'integrations.sourceControl': 'Source control',
  'integrations.githubDescription':
    'Connect GitHub for tasks on your repositories and enhanced codebase context',
  'integrations.gitlabDescription': 'Tasks and merge requests on GitLab are not supported yet.',
  'integrations.loadingStatus': 'Loading connection status…',
  'integrations.statusUnavailable': 'Connection status is unavailable',
  'integrations.loadingProvider': 'Loading {name}',
  'integrations.unavailable': 'Unavailable',
  'integrations.temporarilyUnavailable': 'Temporarily unavailable',
  'integrations.connected': 'Connected',
  'integrations.connectedAs': 'Connected as {accounts}',
  'integrations.repositories.one': '{count} repository',
  'integrations.repositories.other': '{count} repositories',
  'integrations.gitlabDiscoveryOnly':
    'Project discovery only; tasks and merge requests are not supported yet.',
  'integrations.comingSoon': 'Coming soon',
  'integrations.adminSetup': 'Admin setup required',
  'integrations.connect': 'Connect',
  // Why the service would not finish an authorization, by its codes
  // (`connectGitHub` and `connectGitLab` in `lib/api/agents/integrations.ts`).
  'integrations.refused.expired': 'The source-control authorization expired or is invalid.',
  'integrations.refused.failed':
    'The source-control authorization could not be completed. Please try again.',
  'integrations.configureRepositories': 'Configure repositories',
  'integrations.manage': 'Manage',
  'integrations.manageProvider': 'Manage {name}',
  'integrations.reauthorize': 'Reauthorize {name}',
  'integrations.disconnectAccount': 'Disconnect {name}',
  'integrations.disconnecting': 'Disconnecting {name}…',
  'integrations.disconnectConfirm':
    'Disconnect {name}? Agents can no longer use it until you connect it again.',
  'integrations.disconnect': 'Disconnect',
  'integrations.cancel': 'Cancel',
  'integrations.connectedNotice': '{name} connected.',
  'integrations.disconnectedNotice': '{name} disconnected.',
  'integrations.loadFailed': 'Could not load integrations.',
  'integrations.disconnectFailed': 'Could not disconnect {name}.',
  'integrations.disconnectIntegrationFailed': 'Could not disconnect the integration.',
  'integrations.tryAgain': 'Try again',

  'integrations.return.connecting': 'Connecting {name}…',
  'integrations.return.failedTitle': 'Could not connect {name}',
  'integrations.return.back': 'Back to integrations',
  'integrations.return.noCode': '{name} did not return an authorization code.',
  'integrations.return.noState': '{name} did not return the connection state.',
  'integrations.return.failed': 'Could not complete the connection.',
  'integrations.return.ownRepos': 'Use your own repositories too',
  'integrations.return.ownReposBody':
    'GitHub is connected, and the agent can already use repositories an organization gave the App. To choose repositories from your own account, install the App there too.',
  'integrations.return.installOwn': 'Install on my account',
  'integrations.return.installTitle': 'Install the GitHub App',
  'integrations.return.installBody':
    'GitHub authorization succeeded, but this account has no GitHub App installation yet. Install it on your personal account or an organization, and choose the repositories the agent may work on.',
  'integrations.return.install': 'Install GitHub App',
  'integrations.return.notNow': 'Not now',
  // Why a provider sent the browser back without a code: the OAuth error codes
  // of RFC 6749 §4.1.2.1 and the two GitHub adds, each `{code}` as sent.
  'integrations.authError.accessDenied': 'Access was cancelled or denied ({code}).',
  'integrations.authError.invalidRequest':
    'The authorization request was refused as invalid ({code}).',
  'integrations.authError.unauthorizedClient':
    'This app is not allowed to ask for authorization this way ({code}).',
  'integrations.authError.unsupportedResponseType':
    'The server does not support this kind of authorization ({code}).',
  'integrations.authError.invalidScope': 'The requested permissions were refused ({code}).',
  'integrations.authError.serverError': 'The server hit an error while authorizing ({code}).',
  'integrations.authError.temporarilyUnavailable':
    'The server is temporarily unavailable ({code}).',
  'integrations.authError.redirectUriMismatch':
    "The app's registered callback address does not match this site ({code}).",
  'integrations.authError.applicationSuspended': 'The app has been suspended ({code}).',
  'integrations.authError.incomplete': '{name} did not complete the authorization.',
  // `{detail}` is what the link carried, quoted and shortened, never the app's words.
  'integrations.authError.withDetail': '{summary} Unverified detail from the redirect: “{detail}”',
};
