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
  'archive.deleteBodyOne':
    'You will no longer be able to view or restore this session, and any running task is stopped. This cannot be undone. Forked sessions and pushed branches or pull requests are unaffected; a workspace shared with other sessions is kept.',
  'archive.deleteBody':
    'You will no longer be able to view or restore these sessions, and any running task is stopped. This cannot be undone. Forked sessions and pushed branches or pull requests are unaffected; a workspace shared with other sessions is kept.',
  'archive.deleteSkippedOne': '1 session preparing a fork is excluded.',
  'archive.deleteSkipped': '{count} sessions preparing a fork are excluded.',
  'archive.andMoreOne': 'And 1 more session',
  'archive.andMore': 'And {count} more sessions',
} as const;
