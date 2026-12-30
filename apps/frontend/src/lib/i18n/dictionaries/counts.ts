// The translator has no plural rules, so a count that reads differently for one has a string for
// one, and the caller picks. The plurals of some are in the files of their area.

export const countsEn = {
  'environment.variableCountOne': '1 variable',
  'environment.variableCount': '{count} variables',
  'environment.confirmImportOne': 'Import 1 variable',
  'environment.confirmImport': 'Import {count} variables',
  'teams.memberCountOne': '1 member',
  'teams.memberCount': '{count} members',
  'archive.deleteBody':
    'This cannot be undone, and a run in progress is stopped. Forked tasks, pushed branches and pull requests are kept.',
  'archive.deleteUnpushed':
    'Changes not pushed to GitHub are deleted, unless another task shares the workspace.',
  'archive.deleteSkippedOne': '1 task preparing a fork is excluded.',
  'archive.deleteSkipped': '{count} tasks preparing a fork are excluded.',
  'archive.deleteScratchOne':
    '1 of these tasks has no repository, so its files are deleted with it.',
  'archive.deleteScratch':
    '{count} of these tasks have no repository, so their files are deleted with them.',
  'archive.andMoreOne': 'And 1 more task',
  'archive.andMore': 'And {count} more tasks',
  'dashboard.timing.executionsOne': '1 execution',
  'dashboard.timing.executions': '{count} executions',
  'dashboard.timing.toolCallsOne': '1 tool call',
  'dashboard.timing.toolCalls': '{count} tool calls',
  'dashboard.timing.unpairedOne': '1 call had no result and no time.',
  'goal.roundsRunOne': '1 round run',
  'files.filesCountOne': '1 file',
  'attach.mcpToolsOne': '1 tool',
} as const;
