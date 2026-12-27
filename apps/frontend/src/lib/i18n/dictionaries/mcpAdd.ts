import { english } from '../english';

/** The dialog that adds an MCP server: the well-known ones, the public directory and JSON. */
export const mcpAddEn = english({
  'mcpAdd.title': 'Add MCP server',
  'mcpAdd.methods': 'Add methods',
  'mcpAdd.method.servers': 'MCP servers',
  'mcpAdd.method.directory': 'MCP directory',
  'mcpAdd.method.json': 'JSON configuration',
  'mcpAdd.failed': 'Could not add this server.',
  'mcpAdd.guide': '{name} setup guide',
  'mcpAdd.connectWith': 'Connect with',
  'mcpAdd.gitHubRecommended': 'Sign in with GitHub (recommended)',
  'mcpAdd.personalToken': 'Personal access token',
  'mcpAdd.steps.title': 'Connect GitHub in three steps',
  // The link, then the sentence after it.
  'mcpAdd.steps.create': 'Create a token on GitHub',
  'mcpAdd.steps.createThen':
    '. Choose the account or organization and repositories you want to connect.',
  'mcpAdd.steps.access':
    'Give the token access to the repositories your agents need. To push changes and open pull requests, allow Contents and Pull requests read and write access.',
  'mcpAdd.steps.paste': 'Copy the token, paste it below and select Connect GitHub.',
  'mcpAdd.steps.approval':
    'Organization repositories may require an administrator to approve the token.',
  'mcpAdd.token': 'Access token',
  'mcpAdd.gitHubUnavailable':
    'Browser sign-in is not available yet. Ask the service administrator to enable it.',
  'mcpAdd.connect': 'Connect {name}',
  'mcpAdd.hint.program': 'Runs inside each task’s sandbox. No sign-in is needed.',
  'mcpAdd.hint.none': '{name} needs no sign-in.',
  'mcpAdd.hint.gitHub':
    'GitHub asks you to sign in and choose the repositories, then brings you back here.',
  'mcpAdd.hint.oauth': 'Sign in to {name} to choose what your agents can access.',

  'mcpAdd.directory.view': 'Directory view',
  'mcpAdd.directory.recommended': 'Recommended',
  'mcpAdd.directory.all': 'All servers',
  'mcpAdd.directory.back': 'Back to servers',
  'mcpAdd.directory.registry': 'Registry details',
  'mcpAdd.directory.documentation': 'Server documentation',
  'mcpAdd.directory.method': 'Connection method',
  'mcpAdd.directory.authentication': 'Authentication',
  'mcpAdd.directory.detect': 'Detect from server',
  'mcpAdd.directory.bearer': 'Bearer access token',
  'mcpAdd.directory.version': 'Version {version}',
  'mcpAdd.directory.moreSetup':
    'This server needs additional setup. Follow its documentation, then paste its configuration in the JSON tab.',
  'mcpAdd.directory.needsSetup': 'Additional setup required',
  'mcpAdd.directory.search': 'Search MCP servers',
  'mcpAdd.directory.searchHint': 'Search all servers by name, publisher or description',
  'mcpAdd.directory.official': 'Official MCP Registry',
  'mcpAdd.directory.stale': 'Showing saved directory results while the next sync completes.',
  'mcpAdd.directory.unavailable':
    'The directory is temporarily unavailable. You can use these built-in servers or add JSON.',
  'mcpAdd.directory.waiting':
    'The directory is waiting for its first sync. You can use these built-in servers or add JSON.',
  'mcpAdd.directory.retry': 'Retry',
  'mcpAdd.directory.total': '{count} servers',
  'mcpAdd.directory.matching': '{count} matching servers',
  'mcpAdd.directory.noRecommended':
    'No recommended servers available. Browse all servers or add a server in the JSON tab.',
  'mcpAdd.directory.noMatch':
    'No matching servers. Try another name or add a server in the JSON tab.',
  'mcpAdd.directory.previous': 'Previous',
  'mcpAdd.directory.next': 'Next',

  'mcpAdd.json.unnamed': 'MCP server',
  'mcpAdd.json.urlExample': 'URL example',
  'mcpAdd.json.commandExample': 'Command example',
  'mcpAdd.json.configuration': 'MCP configuration',
  'mcpAdd.json.formats': 'JSON or TOML, with one or more servers.',
  'mcpAdd.json.checking': 'Checking configuration…',
  'mcpAdd.json.readFailed': 'Could not read this configuration.',
  'mcpAdd.json.saveFailed': 'Could not save this configuration.',
  'mcpAdd.json.noneAdded': 'No servers were added.',
  'mcpAdd.json.foundOne': '1 server found',
  'mcpAdd.json.found': '{count} servers found',
  'mcpAdd.json.address': 'Address',
  'mcpAdd.json.none': 'none',
  'mcpAdd.json.environment': 'Environment',
  'mcpAdd.json.headers': 'Headers',
  'mcpAdd.json.secret': 'Secret',
  'mcpAdd.json.paths': 'Paths',
  'mcpAdd.json.package': 'Package',
  'mcpAdd.json.valueFor': '{server} · Value for {name}',
  'mcpAdd.json.rejected': 'These entries will not be added',
  'mcpAdd.json.adding': 'Adding servers…',
  'mcpAdd.json.addOne': 'Add 1 server',
  'mcpAdd.json.add': 'Add {count} servers',
});
