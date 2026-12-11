// Settings → Integrations: the source-control providers an owner connects,
// what state each is in, and connecting, managing and disconnecting them.
// Provider names (GitHub, GitLab) are product names, the same in every
// language.

export const integrationsEn = {
  'integrations.sourceControl': 'Source Control',
  'integrations.githubDescription': 'Connect GitHub for agent jobs and enhanced codebase context',
  'integrations.gitlabDescription':
    'Agent jobs and merge requests on GitLab are not supported yet.',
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
    'Project discovery only; Agent jobs and merge requests are not supported yet.',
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
};
