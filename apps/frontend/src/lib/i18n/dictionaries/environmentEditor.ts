import { english } from '../english';

export const environmentEditorEn = english({
  'environment.description':
    'Save how a repository is prepared — variables, install and start scripts, and common commands — so every new task starts ready.',
  'environment.empty':
    'No environments yet. Create one for a repository so new tasks install dependencies and start services on their own.',
  'environment.everyProject': 'Every project',
  'environment.globalVariables': 'Personal global variables',
  'environment.globalScope': 'Used in every project, Scratch included',
  'environment.globalDescription':
    'Used in every project, Scratch included. A variable with the same name in an environment takes precedence.',
  'environment.currentVersion': 'Current',
  'environment.edit': 'Edit',
  'environment.manageItem': 'More actions for {name}',
  'environment.view': 'View',
  'environment.owner': 'Owner',
  'environment.ownerSelf': 'Only you',
  'environment.ownerTeam': 'Team {team}',
  'environment.copyTo': 'Copy to',
  'environment.teamReadOnly':
    'Shared by the team {team}. Only its owner and admins can change it; you can use it, test it, or copy it to make your own.',
  'environment.teamShared':
    'Shared with everyone in {team}. Changes apply to the members’ new tasks.',
  'environment.teamNew':
    'Everyone in {team} can choose it for their tasks. Only the owner and admins can change it.',
  'environment.teamSecrets':
    'Everyone in {team} can use this environment’s Secrets in their tasks, and the agent and commands in those tasks can read their values.',
  'environment.teamGlobals':
    'Each member’s personal global variables apply only while their task runs, not during install; this environment’s own values win.',
  'environment.copy': 'Copy',
  'environment.copyName': '{name} copy',
  'environment.copySecrets':
    'The copy keeps the scripts, actions and Secrets, and is saved as a separate environment.',
  'environment.makeDefault': 'Make default',
  'environment.remove': 'Remove',
  'environment.removeConfirm': 'Remove {name}? Tasks already using it keep their configuration.',
  'environment.cancel': 'Cancel',
  'environment.name': 'Name',
  'environment.namePlaceholder': 'e.g. Development',
  'environment.nameRequired': 'Enter a name for the environment.',
  'environment.repository': 'Repository',
  'environment.chooseRepository': 'Choose repository',
  'environment.repositoryRequired': 'Choose a repository for the environment.',
  'environment.tabs': 'Environment sections',
  'environment.tab.variables': 'Variables',
  'environment.tab.scripts': 'Scripts',
  'environment.tab.actions': 'Actions',
  'environment.tab.test': 'Test',
  'environment.tab.history': 'History',
  'environment.save': 'Save',
  'environment.saveAndTest': 'Save and test',
  'environment.runTest': 'Test',
  'environment.unsaved': 'Unsaved changes',
  'environment.savedForNew': 'Saved. New tasks use this version.',
  'environment.savedGlobal': 'Saved. New tasks use these values.',
  'environment.discardConfirm': 'Discard unsaved changes?',
  'environment.keepEditing': 'Keep editing',
  'environment.discard': 'Discard',
  'environment.variablesHint':
    'Variables are available to project code and the agent. A Secret is never shown again after it is saved.',
  'environment.noVariablesYet': 'No variables yet.',
  'environment.variableName': 'Variable name',
  'environment.value': 'Value',
  'environment.type': 'Type',
  'environment.secretSet': 'Saved — type to replace',
  'environment.moreOptions': 'More options for {name}',
  'environment.removeVariable': 'Remove {name}',
  'environment.phase': 'Available during',
  'environment.both': 'Install and runtime',
  'environment.phaseHelp':
    'Install-only values are not given to the agent or the start script, and runtime-only values are not given to the install script.',
  'environment.fromGlobal': 'From personal global variables',
  'environment.overrideHere': 'Override here',
  'environment.addVariable': 'Add variable',
  'environment.rules': 'Naming and Secret rules',
  'environment.reservedKeys':
    'CLAUDE_*, CODEX_*, PATH, HOME and other platform names are reserved. Use a different name for your application.',
  'environment.inferenceKeys':
    'OPENAI_API_KEY, OPENAI_BASE_URL, ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN and ANTHROPIC_BASE_URL reach your code and the commands the agent runs; the agent’s own model calls still use the platform. Setting one of a provider’s names replaces all of them, so add its base URL too if you use one.',
  'environment.shortSecret':
    'Secrets must contain at least 8 characters. Mark non-sensitive flags such as DEBUG=1 as Plain.',
  'environment.importEnv': 'Import .env',
  'environment.importHint':
    'Paste the contents of a .env file. Values are imported as Secrets unless you mark them Plain.',
  'environment.dotenv': '.env contents',
  'environment.importSavesFirst': 'The environment is saved before the preview.',
  'environment.previewImport': 'Preview',
  'environment.importAdd': 'New',
  'environment.importReplace': 'Replaces saved value',
  'environment.installHelp':
    'Runs once in each new workspace to install dependencies, for example npm ci. Skipped when the workspace starts from a saved installation. Up to 15 minutes.',
  'environment.updateScript': 'Update script (optional)',
  'environment.updateHelp':
    'Runs instead of the install script when a new workspace starts from a saved installation, for steps that follow the source such as code generation or migrations. A saved installation is used only while the lockfiles are unchanged. Up to 15 minutes.',
  'environment.startHelp':
    'Runs after installation and whenever the container restarts. Start background services, wait until they are ready, then exit. Up to 2 minutes.',
  'environment.verifyScript': 'Verification command',
  'environment.verifyHelp':
    'Runs only when you test the environment, to check that it works, for example npm test. Up to 5 minutes.',
  'environment.suggestScript': 'Suggest from lockfiles',
  'environment.useSuggestion': 'Use',
  'environment.noSuggestion':
    'No supported lockfile at the repository root. Write the install command for this project.',
  'environment.platformInfo': 'About the platform environment',
  'environment.platformDescription':
    'Linux sandbox; image tools and resource limits are platform-managed. Public IPv4 TCP 80/443 and the named DNS resolver are available. Private networks and other outbound ports stay blocked. Installation: 15 min; startup: 2 min; verification: 5 min. Stopped containers lose running processes. Platform names such as CLAUDE_* and PATH are reserved.',
  'environment.testHelp':
    'Runs the install script, start script and verification command in a temporary container, without starting an agent. The scripts run for real and can affect external services.',
  'environment.noTest': 'This environment has not been tested yet.',
  'environment.cancelTest': 'Cancel test',
  'environment.olderTest': 'This result is for an earlier version.',
  'environment.testedCommit': 'Commit {sha}',
  'environment.historyEmpty': 'No earlier versions.',
  'environment.restore': 'Restore',
  'environment.restoreConfirm':
    'This saves the version again as version {revision}. Unsaved changes are discarded.',
  'environment.confirmRestore': 'Restore this version',
  'environment.snapshot.rebuild': 'Prebuild again',
  'environment.snapshot.delete': 'Delete saved installation',
  'environment.snapshot.deleteConfirm':
    'Delete the saved installation of {name}? New tasks install from scratch until it is prebuilt again.',
  'environment.snapshot.prebuildAfterTest':
    'A passing test queues a prebuild of this installation. New tasks start from it while the lockfiles are unchanged.',
});
