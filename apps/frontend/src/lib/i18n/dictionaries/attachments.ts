// What a composer adds to a message: the + menu with its files, goal, tools and
// workspace (`composer/ComposerPlusMenu.tsx`); and the files a composer
// carries: each one's chip while it uploads, the reason when the composer
// refuses it before sending, and what it says when files dropped on it cannot
// be read. A sent message names its files in chips too
// (`conversation/SentAttachments.tsx`).

export const attachmentsEn = {
  'attach.workspace': 'Workspace',
  'attach.goal': 'Goal',
  'attach.open': 'Add to message',
  'attach.add': 'Add',
  'attach.tools': 'Tools',
  'attach.file': 'File',
  'attach.back': 'Back',
  'attach.upload': 'Upload files',
  'attach.mcp': 'MCP servers',
  'attach.mcpSearch': 'Search MCP servers…',
  'attach.mcpEmpty': 'No MCP servers connected yet.',
  'attach.mcpNoMatch': 'No server matches.',
  'attach.mcpTools': '{count} tools',
  'attach.mcpAdd': 'Add MCP server',
  'attach.mcpPermissions': 'Tool permissions',
  'attach.mcpPermissionsHint':
    'Agents call these tools without asking. Deny a tool to keep the agent from calling it.',
  'attach.mcpPermissionsClose': 'Close',
  'attach.mcpRetry': 'Try again',
  'attach.mcpManage': 'Manage connection',
  'attach.mcpDisabled': 'turned off',
  'attach.mcpDraft': 'not finished',
  'attach.mcpNeedsSignIn': 'needs sign-in',
  'attach.mcpUnavailable': 'unavailable',
  'attach.mcpNoTools': 'This server advertises no tools yet. Test the connection first.',
  'attach.mcpUnsupported': '{runtime} cannot be given MCP connections',
  'attach.ssh': 'SSH servers',
  'attach.sshEmpty': 'No SSH servers yet.',
  'attach.sshManage': 'Manage SSH connections',
  'attach.sshRetry': 'Try again',
  'attach.skills': 'Skills',
  'attach.skillsDefaults': 'defaults',
  'attach.uploading': 'uploading…',
  'attach.fileCount': '{count} files',
  'attach.fileCountOne': '1 file',
  'attach.remove': 'Remove {name}',
  'attach.dropUnreadableOne': '1 dropped item was not attached: it could not be read.',
  'attach.dropUnreadable': '{count} dropped items were not attached: they could not be read.',
  'attach.dropTooDeepOne': '1 dropped item was not attached: it is more than {depth} folders deep.',
  'attach.dropTooDeep':
    '{count} dropped items were not attached: they are more than {depth} folders deep.',
  'attach.errorPath': 'unusable path',
  'attach.errorEmpty': 'empty, not attached',
  'attach.errorFileTooLarge': 'over {limit}, not attached',
  'attach.errorTotalTooLarge': 'over the {limit} total, not attached',
  'attach.errorTooMany': 'over {limit} files, not attached',
  'attach.dropFailed': 'Could not read dropped files',
  'attach.sent': 'Attached files',
  'attach.sentAt': 'In the sandbox at /uploads/{path}',
};
