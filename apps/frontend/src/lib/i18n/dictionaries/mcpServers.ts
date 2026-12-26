import { english } from '../english';

/** The MCP servers of Settings → Plugins & MCPs. A chat's own use of them is in `mcpSession.ts`. */
export const mcpServersEn = english({
  'mcpServers.title': 'MCP servers',
  'mcpServers.about':
    'Enabled servers are available in every task. The agent calls their tools without asking.',
  'mcpServers.add': 'Add server',
  'mcpServers.loading': 'Loading servers…',
  'mcpServers.empty': 'No MCP servers yet.',
  'mcpServers.refresh': 'Refresh',
  'mcpServers.cancel': 'Cancel',
  'mcpServers.close': 'Close',

  'mcpServers.toolsOne': '1 tool',
  'mcpServers.tools': '{count} tools',
  'mcpServers.resourcesOne': '1 resource',
  'mcpServers.resources': '{count} resources',
  'mcpServers.promptsOne': '1 prompt',
  'mcpServers.prompts': '{count} prompts',
  'mcpServers.noTools': 'No tools discovered',
  'mcpServers.unusedProgram': '{command} · its tools appear once a chat has used it',

  'mcpServers.state.connecting': 'Connecting…',
  'mcpServers.state.off': 'Off',
  'mcpServers.state.signIn': 'Sign-in required',
  'mcpServers.state.connected': 'Connected',
  'mcpServers.state.disconnected': 'Disconnected',
  'mcpServers.state.ready': 'Ready to connect',
  'mcpServers.state.failed': 'Connection failed',
  'mcpServers.signIn': 'Sign in',
  'mcpServers.signInGitHub': 'Sign in with GitHub',
  'mcpServers.signInAgain': 'Sign in again',
  'mcpServers.refreshTools': 'Refresh tools',
  'mcpServers.retry': 'Retry connection',
  'mcpServers.enable': 'Enable {name}',
  'mcpServers.details': 'Server details',
  'mcpServers.detailsOf': 'Server details: {name}',

  'mcpServers.fact.command': 'Command',
  'mcpServers.fact.url': 'URL',
  'mcpServers.fact.connection': 'Connection',
  'mcpServers.fact.online': 'Online service',
  'mcpServers.fact.program': 'Program',
  'mcpServers.fact.server': 'Server',
  'mcpServers.fact.protocol': 'Protocol',
  'mcpServers.fact.credential': 'Credential stored',

  'mcpServers.client.redirect': 'Register this OAuth redirect URI with your provider',
  'mcpServers.client.redirectName': 'OAuth redirect URI',
  'mcpServers.client.id': 'OAuth client ID',
  'mcpServers.client.secret': 'OAuth client secret',
  'mcpServers.client.secretHint':
    'Required for Slack and Google Drive. Leave blank if your provider uses a public client.',
  'mcpServers.client.continue': 'Continue',

  'mcpServers.disconnect': 'Disconnect',
  'mcpServers.disconnectTitle': 'Disconnect MCP server',
  'mcpServers.disconnectConfirm':
    'Disconnect {name}? Agents can no longer use it, and its stored credential is cleared.',

  'mcpServers.said': '{name}: {message}',
  'mcpServers.nowConnected': '{name} connected. {summary}.',
  'mcpServers.signedIn': '{name} signed in.',
  'mcpServers.nowDisconnected': '{name} disconnected.',
  'mcpServers.enabled': '{name} is enabled. Available tools will appear with your next message.',
  'mcpServers.disabled': '{name} is off in all conversations. Your connection is saved.',
  'mcpServers.failed.connect': 'Could not connect. Try again.',
  'mcpServers.failed.refresh': 'Could not refresh your servers.',
  'mcpServers.failed.load': 'Could not load your servers.',
  'mcpServers.failed.signIn': 'Could not start sign-in.',
  'mcpServers.failed.unsafeAddress': 'This server returned an unsafe sign-in address.',
  'mcpServers.failed.disconnect': 'Could not disconnect the server.',
  'mcpServers.failed.update': 'Could not update this server.',

  // What an OAuth server that sent the reader back without a grant said (RFC 6749 §4.1.2.1, plus
  // the two GitHub adds).
  'mcpServers.auth.failed': 'Sign-in did not complete. Try again.',
  'mcpServers.auth.failedBecause': 'Sign-in did not complete: {why} ({code}). Try again.',
  'mcpServers.auth.accessDenied': 'access was cancelled or denied',
  'mcpServers.auth.invalidRequest': 'the authorization request was refused as invalid',
  'mcpServers.auth.unauthorizedClient': 'this app is not allowed to ask for authorization this way',
  'mcpServers.auth.unsupportedResponseType':
    'the server does not support this kind of authorization',
  'mcpServers.auth.invalidScope': 'the requested permissions were refused',
  'mcpServers.auth.serverError': 'the server hit an error while authorizing',
  'mcpServers.auth.temporarilyUnavailable': 'the server is temporarily unavailable',
  'mcpServers.auth.redirectUriMismatch':
    'the app’s registered callback address does not match this site',
  'mcpServers.auth.applicationSuspended': 'the app has been suspended',
});
