import { english } from '../english';

export const integrationsEn = english({
  'integrations.sourceControl': 'Source control',
  'integrations.notConnected': 'Not connected',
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
  'integrations.unreachable': '{name} cannot be reached, some repositories may be missing',
  'integrations.withheld.singleSignOn':
    '{organization} opens its repositories only after its single sign-on. Sign in there, then reauthorize GitHub.',
  'integrations.withheld.ipAllowList':
    '{organization} opens its repositories only to addresses on its IP allow list. One of its owners has to add the address of this service on GitHub.',
  'integrations.withheld.appSuspended':
    'The GitHub App is suspended for {organization}. Whoever manages {organization} on GitHub can end the suspension.',
  'integrations.withheld.unnamed':
    'An organization that requires its single sign-on is left out. If you need its repositories, sign in to it on GitHub, then reauthorize GitHub.',
  'integrations.withheld.signIn': 'Sign in to {organization}',
  'integrations.reading': 'still reading your repositories…',
  'integrations.accessEnded': 'Access to {name} has ended.',
  'integrations.addressChanged': 'This site uses another address for {name} now.',
  'integrations.comingSoon': 'Coming soon',
  'integrations.adminSetup': 'Admin setup required',
  'integrations.connect': 'Connect',
  'integrations.configureRepositories': 'Configure repositories',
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
  'integrations.disconnectedHereNotice':
    '{name} disconnected here. {name} still lists the authorization: remove it in your settings there.',
  'integrations.loadFailed': 'Could not load integrations.',
  'integrations.disconnectFailed': 'Could not disconnect {name}.',
  'integrations.disconnectIntegrationFailed': 'Could not disconnect the integration.',

  'integrations.return.connecting': 'Connecting {name}…',
  'integrations.return.failedTitle': 'Could not connect {name}',
  'integrations.return.back': 'Back to integrations',
  'integrations.return.noCode': '{name} did not return an authorization code.',
  'integrations.return.noState': '{name} did not return the connection state.',
  'integrations.return.failed': 'Could not complete the connection.',
  'integrations.return.ownRepos': 'Use your own repositories too',
  'integrations.return.ownReposBody':
    'The agent can already use your organization’s repositories. To add your own, install the App on your account too.',
  'integrations.return.installOwn': 'Install on my account',
  'integrations.return.installTitle': 'Install the GitHub App',
  'integrations.return.installBody':
    'Install it on your account or an organization, and choose the repositories the agent may work on.',
  'integrations.return.install': 'Install GitHub App',
  'integrations.return.notNow': 'Not now',
  'integrations.return.continue': 'Continue',
  'integrations.return.tryAgain': 'Try again',
  'integrations.return.requestedTitle': 'Waiting for approval',
  'integrations.return.requestedBody':
    'An owner of the organization has to approve the GitHub App. Once they have, connect GitHub again.',
  'integrations.return.unlistedTitle': 'GitHub has not listed the installation yet',
  'integrations.return.unlistedBody': 'This can take a moment.',
  'integrations.return.checkAgain': 'Check again',
  // The OAuth error codes of RFC 6749 §4.1.2.1 and the two GitHub adds.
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
    'The app’s registered callback address does not match this site ({code}).',
  'integrations.authError.applicationSuspended': 'The app has been suspended ({code}).',
  'integrations.authError.incomplete': '{name} did not complete the authorization.',
  // `{detail}` is what the link carried, never the app's words.
  'integrations.authError.withDetail': '{summary} Unverified detail from the redirect: “{detail}”',
});
