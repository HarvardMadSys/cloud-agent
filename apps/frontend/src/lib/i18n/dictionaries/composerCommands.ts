// The menu of commands a composer opens when a message starts with `/`
// (`composer/ComposerCommandMenu.tsx`), its `/goal` command, and the commands
// that act on the task (`/stop`, `/retry`, `/fork`, `/model`, `/diff`,
// `/export`). The `/context` command is in `./contextParity.ts`.

export const composerCommandsEn = {
  'commands.title': 'Commands',
  'commands.goal': 'Goal',
  'commands.goalHint': 'Set or view the goal for a long-running task',
  'commands.stop': 'Stop',
  'commands.stopHint': 'Stop the current run',
  'commands.retry': 'Retry',
  'commands.retryHint': 'Send your last message again as a new run',
  'commands.fork': 'Fork',
  'commands.forkHint': 'Start a new task from this run that shares its workspace',
  'commands.model': 'Model',
  'commands.modelHint': 'Choose the model for your next message',
  'commands.diff': 'Diff',
  'commands.diffHint': 'Open Changes, the diff of this task’s whole workspace',
  'commands.export': 'Export',
  'commands.exportHint': 'Download the task log',
  // Why a command cannot act now, in place of its line in the menu.
  'commands.stopIdle': 'Nothing is running.',
  'commands.stopping': 'This run is already stopping.',
  'commands.modelUnavailable': 'No model can be chosen for this task right now.',
  'commands.exporting': 'Downloading the task log…',
};
