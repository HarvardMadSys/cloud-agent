import { english } from '../english';

export const mcpSessionEn = english({
  'mcpSession.about':
    'The agent calls the tools of these servers without asking. Deny a tool to keep the agent from calling it.',
  'mcpSession.manage': 'Manage servers',
  'mcpSession.refresh': 'Refresh',
  'mcpSession.refreshing': 'Refreshing…',
  'mcpSession.loading': 'Loading servers…',
  'mcpSession.loadFailed': 'Could not load MCP settings.',
  'mcpSession.empty': 'No MCP servers yet.',
  'mcpSession.off': 'Off for this task',
  'mcpSession.attention': 'Needs attention',
  'mcpSession.enabled.one': '{count} tool · Enabled',
  'mcpSession.enabled.other': '{count} tools · Enabled',
  'mcpSession.use': 'Use {name} in this task',
  'mcpSession.unavailable': 'This server is currently unavailable.',
  'mcpSession.permissions': 'Tools and permissions',
  'mcpSession.policy': 'Policy for {name}',
  'mcpSession.policy.deny': 'Deny',
  'mcpSession.policy.allow': 'Allow',
  'mcpSession.prompts': 'Prompts',
  'mcpSession.resources': 'Resources',
  'mcpSession.resourceTemplates': 'Resource templates',
  'mcpSession.save': 'Save permissions',
  'mcpSession.reset': 'Reset to allow every tool',
  'mcpSession.saveFailed': 'Could not save server settings.',
  'mcpSession.saved':
    'Permissions saved. Restrictions apply immediately; newly available tools appear with your next message.',
  'mcpSession.wasReset': 'Permissions reset. Every tool is allowed.',
  'mcpSession.turnedOn': '{name} will be available with your next message.',
  'mcpSession.turnedOff': '{name} is off for this conversation.',
  'mcpSession.aliases':
    'Duplicate connection aliases were adjusted. Save permissions to apply these names.',
  'mcpSession.programTools': 'Its tools appear once a task has used it.',
  'mcpSession.noTools': 'No tools discovered yet.',
  'mcpSession.refreshConnection': 'Refresh the connection',
});
