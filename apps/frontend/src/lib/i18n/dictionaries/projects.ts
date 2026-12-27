import { english } from '../english';

export const projectsEn = english({
  'projects.close': 'Close project dialog',
  'projects.tabs': 'Project settings tabs',
  'projects.tab.repositories': 'Repositories',
  'projects.tab.environment': 'Environment',
  'projects.selectReposLabel': 'Select Repository(s)',
  'projects.addRepo': 'Add Repository',
  'projects.nameLabel': 'Project name',
  'projects.namePlaceholder': 'e.g. Checkout Stack',
  'projects.nameRequired': 'Enter a project name.',
  'projects.reposRequired': 'Select at least one repository.',
  'projects.reposLimit': 'A project can bind at most {max} repositories.',
  'projects.mountPathLabel': 'Mount directory for {repo}',
  'projects.mountInvalid': 'Use letters, numbers, dots, underscores or hyphens.',
  'projects.mountDuplicate': 'Each repository needs a unique /workspace/<dir> path.',
  'projects.removeRepo': 'Remove {repo}',
  'projects.frozenNotice':
    'Changes apply to new tasks. Existing tasks keep the repositories they started with.',
  'projects.envCreateFirst':
    'Save this project first to configure its built-in environment, scripts and secrets.',
  'projects.envLoading': 'Loading project environment…',
  'projects.envHint':
    'Runs across /workspace/<dir> for every new task in this project, inheriting your Global Variables.',
  'projects.envSaved': 'Environment saved.',
  'projects.save': 'Save project',
  'projects.create': 'Create project',
  'projects.saveEnvironment': 'Save environment',
  'projects.saving': 'Saving…',
  'projects.cancel': 'Cancel',
  'projects.deleteTitle': 'Delete “{name}”?',
  'projects.deleteHint': 'Choose what happens to existing tasks in this project:',
  'projects.deleteKeep': 'Keep tasks (retain existing conversations and workspaces)',
  'projects.deleteArchive': 'Archive all tasks in this project',
  'projects.deletePurge': 'Delete all tasks in this project',
  'projects.deleteConfirm': 'Delete project',
  'projects.deleting': 'Deleting…',
});
