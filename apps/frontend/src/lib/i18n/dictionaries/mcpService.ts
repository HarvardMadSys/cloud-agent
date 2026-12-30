import { english } from '../english';

/**
 * Fixed sentences of the control plane about MCP servers, word for word as it sends them
 * (`mcp_connections.py`, `mcp_authorization.py`, `oauth.py`, `sandbox_servers.py`,
 * `server_words.py`). `serviceText`
 * finds the translation by the English. One that is not here shows as it came.
 */
export const mcpServiceEn = english({
  'mcpService.github':
    'Read repositories, push file changes and create pull requests with your GitHub account.',
  'mcpService.slack': 'Search conversations and work with messages in your Slack workspace.',
  'mcpService.slackNote':
    'Slack requires a registered internal or Marketplace app. Have its OAuth client id and client secret ready, and register the callback URL shown during sign-in.',
  'mcpService.googleDrive': 'Find files and work with documents in your Google Drive.',
  'mcpService.googleDriveNote':
    'Google Drive MCP requires Workspace Developer Preview membership. Enable the Drive API and Google Drive MCP API in your Google Cloud project before connecting.',
  'mcpService.googleDriveClientNote':
    'Have your OAuth client id and client secret ready, and register the callback URL shown during sign-in.',
  'mcpService.linear': "Find issues, plan projects and keep your team's work up to date.",
  'mcpService.notion': 'Search your workspace and work with pages, docs and project notes.',
  'mcpService.context7': 'Look up current library documentation and code examples.',
  'mcpService.playwright':
    "Open the task's own localhost app in the sandbox browser, click, fill in forms, read the page and take screenshots.",
  'mcpService.chromeDevtools':
    'Debug pages in the sandbox browser: console messages, network requests, performance traces and screenshots.',
  'mcpService.sandboxBrowserNote': 'It drives the browser the chat and its Forks share.',

  'mcpService.startsWithChat':
    'This server starts with a chat. Its tools appear here once a chat has used it.',
  'mcpService.commandRefused':
    'This command can no longer run in a chat. Edit and save it to see what to change.',
  'mcpService.clientRequired':
    "this server does not support automatic client registration. Provide a client id for it in the connection's auth settings.",
  'mcpService.clientAndSecretRequired':
    "this server does not support automatic client registration. Provide a client id and secret for it in the connection's auth settings.",
  'mcpService.clientSecretMissing':
    "this authorization server requires a client secret. Provide the registered client's secret in the connection's auth settings.",
  'mcpService.clientOutdated':
    'this server now signs in at another authorization server, where the saved client is not used. Provide a client id, and its secret if it has one, for the new one.',
  'mcpService.secretRequired':
    'this server requires a registered client secret and does not allow automatic registration. Provide a client id and secret for it.',
  'mcpService.gitHubSignInUnavailable':
    'GitHub browser sign-in is not available yet. Use a personal access token or ask the service administrator to enable it.',
  'mcpService.redirected':
    'the server redirects this request, and a connection does not follow a redirect',
  'mcpService.slashMissing':
    'the server expects a slash at the end of this address: remove this connection and add it again with the slash',
  'mcpService.slashExtra':
    'the server expects no slash at the end of this address: remove this connection and add it again without the slash',
  'mcpService.notProvided': '(not provided)',

  // The reasons a sign-in's return sends as `mcp_message`; see `describeMcpAuthorizationFailure`.
  'mcpService.return.cancelled': 'GitHub sign-in was cancelled. You can try again.',
  'mcpService.return.incomplete': 'missing state or code',
  'mcpService.return.needsSession':
    'sign in to the account that started this authorization, then sign in to the server again',
  'mcpService.return.expired':
    'this authorization expired, was already used, or was started by another account',
  'mcpService.return.otherConnection': 'this authorization is not for that connection',
  'mcpService.return.removed': 'that connection was removed',
  'mcpService.return.reconfigured': 'the connection was reconfigured',
  'mcpService.return.reconnected': 'the connection was reconnected',
  'mcpService.return.replaced': 'a newer authorization replaced this one',
  'mcpService.return.unreadable': 'this flow could not be read',
  'mcpService.return.changed': 'the connection changed during authorization',
});
