// Counts that read differently for one: "1 variable", "3 variables", and the
// sentences around them ("this session", "these sessions"). The translator has
// no plural rules, so each count has a string for one beside the string for any
// other number, and the caller picks by the count. Each pair is kept together
// here, so a new count gets its singular too.

export const countsEn = {
  'environment.variableCountOne': '1 variable',
  'environment.variableCount': '{count} variables',
  'environment.confirmImportOne': 'Import 1 variable',
  'environment.confirmImport': 'Import {count} variables',
  'teams.memberCountOne': '1 member',
  'teams.memberCount': '{count} members',
  'adminAccounts.totalOne': '1 account',
  'adminAccounts.total': '{count} accounts',
  'adminAccounts.mail.recipientsOne': '1 recipient (verified addresses only) · {subject}',
  'adminAccounts.mail.recipients': '{count} recipients (verified addresses only) · {subject}',
  'adminAccounts.mail.entryOne': '{status} · 1 recipient · {when}',
  'adminAccounts.mail.entry': '{status} · {count} recipients · {when}',
  'adminAccounts.mail.confirmSendTextOne': 'Send this message to 1 account now?',
  'adminAccounts.mail.confirmSendText': 'Send this message to {count} accounts now?',
  'adminAccounts.mail.confirmScheduleTextOne': 'Schedule this message to 1 account for {when}?',
  'adminAccounts.mail.confirmScheduleText': 'Schedule this message to {count} accounts for {when}?',
  'adminAccounts.mail.sendToOne': 'Send to 1 account',
  'adminAccounts.mail.sendTo': 'Send to {count} accounts',
  'adminAccounts.mail.scheduleForOne': 'Schedule for 1 account',
  'adminAccounts.mail.scheduleFor': 'Schedule for {count} accounts',
  'adminAccounts.mail.queuedOne': 'Queued for 1 account.',
  'adminAccounts.mail.queued': 'Queued for {count} accounts.',
  'adminAccounts.mail.cancelConfirmOne': 'Cancel this message to 1 account? It will not be sent.',
  'adminAccounts.mail.cancelConfirm':
    'Cancel this message to {count} accounts? It will not be sent.',
  'adminAccounts.erase.rowsOne': 'Erased 1 row of Agent data.',
  'adminAccounts.erase.rows': 'Erased {count} rows of Agent data.',
  'adminAccounts.policy.purgedOne': 'Deleted 1 sign-in record.',
  'adminAccounts.policy.purged': 'Deleted {count} sign-in records.',
  // The plural, `adminAccounts.policy.purgeConfirm`, stays in accountAdmin.ts.
  'adminAccounts.policy.purgeConfirmOne':
    'Delete every account’s sign-in records older than 1 day? This cannot be undone.',
  'adminAccounts.policy.deleteOlderOne': 'Delete the records older than 1 day',
  'adminAccounts.policy.deleteOlder': 'Delete the records older than {days} days',
  'archive.deleteBodyOne':
    'You will no longer be able to view or restore this task, and a run in progress is stopped. This cannot be undone. Forked tasks and pushed branches or pull requests are unaffected; a workspace shared with other tasks is kept.',
  'archive.deleteBody':
    'You will no longer be able to view or restore these tasks, and a run in progress is stopped. This cannot be undone. Forked tasks and pushed branches or pull requests are unaffected; a workspace shared with other tasks is kept.',
  'archive.deleteSkippedOne': '1 task preparing a fork is excluded.',
  'archive.deleteSkipped': '{count} tasks preparing a fork are excluded.',
  'archive.deleteScratchOne':
    '1 of these tasks has no repository. Its files are only in its workspace and are deleted with it.',
  'archive.deleteScratch':
    '{count} of these tasks have no repository. Their files are only in their workspaces and are deleted with them.',
  'archive.andMoreOne': 'And 1 more task',
  'archive.andMore': 'And {count} more tasks',
  'dashboard.timing.executionsOne': '1 execution',
  'dashboard.timing.executions': '{count} executions',
  'dashboard.timing.toolCallsOne': '1 tool call',
  'dashboard.timing.toolCalls': '{count} tool calls',
  // The plural, `dashboard.timing.unpaired`, stays in contextDashboard.ts.
  'dashboard.timing.unpairedOne': '1 call had no result and no time.',
  // The plurals of these stay in accountAdmin.ts.
  'adminAccounts.waitedOne': '1 day',
  'adminAccounts.sameNameOne': 'Another account already has the name “{name}”:',
  'adminAccounts.erase.archivesOne':
    '1 sandbox archive remains in object storage under its retention policy.',
  'adminAccounts.erase.teamsOne': '1 team it owned alone was deleted.',
  'adminAccounts.erase.environmentsOne': '1 team environment it made stays with its team.',
  // The plurals of these stay in their own dictionaries.
  'goal.roundsRunOne': '1 round run',
  'files.filesCountOne': '1 file',
  'attach.mcpToolsOne': '1 tool',
} as const;
