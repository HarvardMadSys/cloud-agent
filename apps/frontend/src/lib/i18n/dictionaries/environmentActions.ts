// The Actions tab of the environment dialog: named commands a task can run
// with one click, and what the dialog says about one the service would refuse.

export const environmentActionsEn = {
  'environment.actionsHelp':
    "Saved commands you can run with one click from a task's Environment panel, such as running tests or a dev server.",
  'environment.noActions': 'No actions yet.',
  'environment.actionName': 'Action name',
  'environment.command': 'Command',
  'environment.directory': 'Working directory',
  'environment.moveUp': 'Move up',
  'environment.moveDown': 'Move down',
  'environment.removeAction': 'Remove action',
  'environment.addAction': 'Add action',
  'environment.actionLimit': 'An environment can have up to {number} actions.',
  'environment.actionNameRequired': 'Enter a name for action {number}.',
  'environment.actionNameTaken': 'Rename action {number}: action {first} already has that name.',
  'environment.actionCommandRequired': 'Enter a command for action {number}.',
  'environment.actionDirectoryInvalid':
    'The working directory of action {number} must be inside the workspace: a relative path such as . or apps/web.',
};
