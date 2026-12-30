import { english } from '../english';

export const environmentEditorEn = english({
  'environment.empty':
    'No environments yet. Create one to install a repository’s dependencies for new tasks.',
  'environment.everyProject': 'Every project',
  'environment.globalVariables': 'Personal global variables',
  'environment.globalDescription':
    'Used in Scratch too. A variable with the same name in an environment takes precedence.',
  'environment.currentVersion': 'Current',
  'environment.edit': 'Edit',
  'environment.manageItem': 'More actions for {name}',
  'environment.view': 'View',
  'environment.owner': 'Owner',
  'environment.ownerSelf': 'Only you',
  'environment.ownerTeam': 'Team {team}',
  'environment.copyTo': 'Copy to',
  'environment.teamReadOnly':
    'Only the owner and admins of {team} can change this. Copy it to make your own.',
  'environment.teamShared': 'Changes apply to new tasks of everyone in {team}.',
  'environment.teamNew': 'Everyone in {team} can use it. Only the owner and admins can change it.',
  'environment.teamSecrets':
    'Everyone in {team} can use these Secrets, and the agent in their tasks can read them.',
  'environment.teamGlobals':
    'Each member’s personal global variables apply only while their task runs, not during install. This environment’s values win.',
  'environment.changedElsewhere':
    'This environment was changed elsewhere. Open it again to test it.',
  'environment.copy': 'Copy',
  'environment.copyName': '{name} copy',
  'environment.copySecrets': 'The copy includes the Secrets.',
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
  'environment.savedElsewhere':
    'A newer version was saved. You now see version {revision}, and your changes are kept. Check it, then try again.',
  'environment.changedInBoth': 'Also changed there: {fields}. Saving keeps yours.',
  'environment.unsureSecrets': 'May have changed there too: {names}. Saving keeps yours.',
  'environment.secretsElsewhere': 'Secrets replaced there: {names}.',
  'environment.secretsRemoved': 'Secrets removed there: {names}.',
  'environment.goneElsewhere':
    'This environment is no longer available and cannot be saved. Copy what you still need.',
  'environment.unsaved': 'Unsaved changes',
  'environment.savedForNew': 'Saved. New tasks use this version.',
  'environment.savedGlobal': 'Saved. New tasks use these values.',
  'environment.discardConfirm': 'Discard unsaved changes?',
  'environment.keepEditing': 'Keep editing',
  'environment.discard': 'Discard',
  'environment.variablesHint':
    'Your code and the agent can read every variable. A Secret is not shown again after it is saved.',
  'environment.noVariablesYet': 'No variables yet.',
  'environment.variableName': 'Variable name',
  'environment.value': 'Value',
  'environment.type': 'Type',
  'environment.secretSet': 'Saved — type to replace',
  'environment.secretEmpty': 'No value — type to set one',
  'environment.emptyValue': 'No value',
  'environment.secretLineBreaks':
    'Line breaks kept: {count}. To change this value, clear it and enter it again.',
  'environment.clearValue': 'Clear',
  'environment.clearValueOf': 'Clear the value of {name}',
  'environment.moreOptions': 'More options for {name}',
  'environment.removeVariable': 'Remove {name}',
  'environment.phase': 'Available during',
  'environment.both': 'Install and runtime',
  'environment.phaseHelp':
    'Install-only values never reach the agent or the start script. Runtime-only values never reach the install script.',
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
  'environment.dotenv': '.env contents',
  'environment.importSavesFirst': 'The environment is saved before the preview.',
  'environment.previewImport': 'Preview',
  'environment.importAdd': 'New',
  'environment.importReplace': 'Replaces saved value',
  'environment.installHelp':
    'Runs once in each new workspace, for example npm ci. Skipped when the workspace starts from a saved installation. Up to 15 minutes.',
  'environment.updateScript': 'Update script (optional)',
  'environment.updateHelp':
    'Runs in place of the install script when a workspace starts from a saved installation, for steps such as code generation. A saved installation is used only while the lockfiles are unchanged. Up to 15 minutes.',
  'environment.startHelp':
    'Runs after installation and whenever the container restarts. Start your services, wait until they are ready, then exit. Up to 2 minutes.',
  'environment.verifyScript': 'Verification command',
  'environment.verifyHelp': 'Runs only in a test, for example npm test. Up to 5 minutes.',
  'environment.scriptTooLong': '{script}: {count} characters. The limit is {max}.',
  'environment.suggestScript': 'Suggest from lockfiles',
  'environment.useSuggestion': 'Use',
  'environment.noSuggestion':
    'No supported lockfile at the repository root. Write the install command for this project.',
  'environment.platformInfo': 'About the platform environment',
  'environment.platformDescription':
    'Linux sandbox; image tools and resource limits are platform-managed. Public IPv4 TCP 80/443 and the named DNS resolver are available. Private networks and other outbound ports stay blocked. Installation: 15 min; startup: 2 min; verification: 5 min. Stopped containers lose running processes. Platform names such as CLAUDE_* and PATH are reserved.',
  'environment.noTest': 'Not tested yet.',
  'environment.testEffects':
    'A test runs the scripts for real, so they can affect outside services.',
  'environment.cancelTest': 'Cancel test',
  'environment.olderTest': 'This result is for an earlier version.',
  'environment.testedCommit': 'Commit {sha}',
  'environment.historyEmpty': 'No earlier versions.',
  'environment.olderVersions': 'Show older versions',
  'environment.restore': 'Restore',
  'environment.restoreConfirm':
    'This saves the version again as version {revision}. Unsaved changes are discarded.',
  'environment.confirmRestore': 'Restore this version',
  'environment.snapshot.rebuild': 'Prebuild again',
  'environment.snapshot.delete': 'Delete saved installation',
  'environment.snapshot.deleteConfirm':
    'Delete the saved installation of {name}? New tasks install from scratch until it is prebuilt again.',
  'environment.snapshot.prebuildAfterTest':
    'New tasks start from this installation once it is prebuilt.',
});
