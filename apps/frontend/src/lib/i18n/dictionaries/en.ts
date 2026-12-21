import { countsEn } from './counts';
import { integrationsEn } from './integrations';
import { notificationsEn } from './notifications';
import { skillsEn } from './skills';
import { accountsEn } from './accounts';
import { landingEn } from './landing';
import { composerEn } from './composer';
import { environmentActionsEn } from './environmentActions';
import { attachmentsEn } from './attachments';
import { modelSelectionEn } from './modelSelection';
import { usageEn } from './usage';
import { taskPageEn } from './taskPage';
import { homeSuggestionsEn } from './homeSuggestions';
import { taskListEn } from './taskList';
import { gettingStartedEn } from './gettingStarted';
import { sidebarTimeEn } from './sidebarTime';
import { environmentEn } from './environment';
import { settingsEn } from './settings';
import { teamsEn } from './teams';

/**
 * The source dictionary.
 *
 * English is the key set: every other language is typed as a total map over
 * these keys, so adding a string here fails the type-check until it has been
 * translated everywhere. That is deliberate — a language that silently falls
 * back for half its screens is worse than one we never shipped, because the
 * reader cannot tell the difference between "untranslated" and "broken".
 *
 * Placeholders are `{name}` and are substituted by `translate()`.
 */
export const en = {
  ...accountsEn,
  ...landingEn,
  ...countsEn,
  ...environmentEn,
  ...environmentActionsEn,
  'attach.workspace': 'Workspace',

  'rewrite.button': 'Improve prompt',
  'rewrite.hint': 'Improves this draft with the selected model. Nothing is sent to the agent.',
  'rewrite.clarify': 'Ask clarification questions first',
  'rewrite.questionsTitle': 'Add a few details',
  'rewrite.questionsHint': 'Answer these questions to create a more complete prompt.',
  'rewrite.generate': 'Generate prompt',
  'rewrite.generating': 'Improving…',
  'rewrite.asking': 'Preparing questions…',
  'rewrite.cancel': 'Cancel',
  'rewrite.error': 'Could not improve your prompt. Please try again.',
  'rewrite.invalidResponse': "The model's answer was incomplete. Please try again.",
  'rewrite.applied': 'Prompt improved. Review it before sending.',
  ...taskPageEn,
  'deployment.version': 'Version',
  'deployment.date': 'Deployed',
  'deployment.unavailable': 'Not available',
  // ── Shell chrome ────────────────────────────────────────────────────────
  'nav.aria': 'Product navigation',
  'nav.skipToWorkspace': 'Skip to workspace',
  'nav.status': 'Status',
  'nav.docs': 'Documentation',
  'nav.agents': 'Tasks',
  'nav.admin': 'Admin',
  'nav.logOut': 'Log out',
  'nav.logOutFailed': 'Could not log out. You are still signed in; try again.',
  'nav.switchAccount': 'Switch account',
  'session.switchedElsewhere':
    'You switched to another account in a different tab, so this tab went back to the start.',
  'nav.account': 'Account menu',
  'nav.help': 'Help',
  'nav.docsNamed': '{name} docs',
  'nav.contact': 'Contact us',
  'nav.expandTaskList': 'Expand task list',
  'nav.collapseTaskList': 'Collapse task list',

  'shell.renderError.title': 'This page could not be displayed',
  'shell.renderError.body':
    'Something on it failed to render. Retry, or open another task or page.',

  // ── Sidebar ─────────────────────────────────────────────────────────────
  'sidebar.pinned': 'Pinned',
  'sidebar.projects': 'Projects',
  'sidebar.addWorkspace': 'New project',
  'sidebar.closeWorkspacePicker': 'Close project picker',
  'sidebar.searchRepositories': 'Search repositories…',
  'sidebar.workspaceAdded': 'Already added',
  'sidebar.noRepositories': 'No matching repositories.',
  'sidebar.manageRepositories': 'Manage repository access',
  'sidebar.viewOptions': 'View options',
  'sidebar.groupBy': 'Group by',
  'sidebar.orderBy': 'Order by',
  'sidebar.byProject': 'Project',
  'sidebar.inOneList': 'In one list',
  'sidebar.manual': 'Manual',
  'sidebar.lastUpdated': 'Last updated',
  'sidebar.searchScope': 'Search scope',
  'sidebar.searchScopeUnavailable': 'Open a project to limit search to it',
  'sidebar.searchAllProjects': 'Search all projects',
  'sidebar.searchCurrentProject': 'Search only {repo}',
  'sidebar.search': 'Search tasks',
  'sidebar.searchPlaceholder': 'Search titles or repositories…',
  'sidebar.allProjects': 'All projects',
  'sidebar.currentProject': 'Current project',
  'sidebar.includeArchived': 'Include archived',
  'sidebar.noMatches': 'No matching tasks. Try another title or repository.',
  'sidebar.loadMore': 'Show more',
  'sidebar.retry': 'Retry',
  'sidebar.closeSearch': 'Close search',
  'sidebar.unread': 'Unread result',
  'sidebar.needsReview': 'Needs review',
  'sidebar.waitingForAnswer': 'Waiting for your answer',
  'sidebar.reorderHint': 'Drag to reorder, or press Alt + Arrow Up / Down',
  'sidebar.moved': 'Order updated',
  'sidebar.newTask': 'New task',
  'sidebar.archived': 'Archived',
  'sidebar.noJobs': 'No tasks yet.',
  'sidebar.resize': 'Resize task list',
  'sidebar.newTaskIn': 'New task in {project}',
  'sidebar.runningOrQueued': '{count} running or queued',
  'sidebar.pin': 'Pin {title}',
  'sidebar.unpin': 'Unpin {title}',
  'sidebar.pinTask': 'Pin task',
  'sidebar.unpinTask': 'Unpin task',
  'sidebar.archive': 'Archive {title}',
  'sidebar.archiveTask': 'Archive task',
  'sidebar.archiveFailed': 'Could not archive the task.',
  'sidebar.moreActions': 'More actions for {title}',
  'sidebar.moreActionsTask': 'More actions',
  'sidebar.deleteForever': 'Permanently delete…',
  'sidebar.pinFailed': 'Could not pin the task.',
  ...sidebarTimeEn,

  // ── Homepage profile ────────────────────────────────────────────────────
  ...homeSuggestionsEn,
  // How the avatar is made, under My Settings → Profile (`AvatarGuide`).
  'avatarGuide.title': 'How your avatar is generated',
  'avatarGuide.choice':
    'Your uploaded profile image is your avatar. When you have no uploaded image, your Pokémon companion is used instead.',
  'avatarGuide.generation':
    'Your Pokémon avatar is assembled from layered illustrated shapes, without a photo or an image-generation model. On New task, its habitat and work badges come from English keywords in up to your 50 most recent eligible requests across projects. On this page, your companion keeps its default habitat, with no badges.',
  'avatarGuide.character': 'Your Pokémon companion',
  'avatarGuide.characterDescription':
    'Your account gets Pikachu, Bulbasaur, Charmander, Squirtle, Eevee, Gengar, or Jigglypuff with a consistent pose and expression. Silhouette, ears, tail, and face are layered together; familiar Pokémon colors stay the same.',
  'avatarGuide.theme': 'Habitat palette',
  'avatarGuide.themeDescription':
    'The backdrop, halo, and platform take their colors from your most frequently detected work area, creating a little habitat around your companion.',
  'avatarGuide.badges': 'Work orbit',
  'avatarGuide.badgesDescription':
    'The largest badge at the top right shows your leading work area; the left badge shows the second. Smaller badges below show the rest of your recent mix. They describe topics, not skill levels or achievements.',
  'avatarGuide.default': 'Default habitat',
  'avatarGuide.defaultDescription':
    'When no work area is recognized, your companion keeps an account-specific default habitat with decorative details instead of work badges.',
  'avatarGuide.legend': 'Work area colors and badges',
  'avatarGuide.legend.backend': 'Code brackets · Blue · Backend and APIs',
  'avatarGuide.legend.frontend': 'Window · Rose · Frontend and UI',
  'avatarGuide.legend.testing': 'Checkmark · Green · Testing',
  'avatarGuide.legend.debugging': 'Bug · Gold · Reliability and debugging',
  'avatarGuide.legend.security': 'Shield · Violet · Security',
  'avatarGuide.legend.data': 'Database · Teal · Data and storage',
  'avatarGuide.legend.deployment': 'Cloud · Peach · Deployment and infrastructure',
  'avatarGuide.controls':
    'The habitat and badges are worked out from your latest requests each time you open New task. Nothing is stored, and memory settings do not affect them; your companion, pose and expression never change.',

  // ── Settings ────────────────────────────────────────────────────────────
  ...settingsEn,
  ...integrationsEn,
  ...composerEn,
  ...attachmentsEn,
  ...modelSelectionEn,
  ...usageEn,
  ...notificationsEn,
  ...taskListEn,

  'sessionArchive.badge': 'Archived',
  'sessionArchive.back': 'Archived tasks',
  'sessionArchive.title': 'This task is archived',
  'sessionArchive.body':
    'You can read the messages and browse files. Unarchive to continue working.',
  'sessionArchive.running':
    'This run is still active. Archiving does not stop it. Unarchive to send another message.',
  'sessionArchive.contextLost':
    'You can unarchive and review this task, but it can’t take more messages. Continue its work in a new task.',
  'sessionArchive.restore': 'Unarchive',
  'sessionArchive.continue': 'Unarchive and continue',
  'sessionArchive.restoring': 'Unarchiving…',
  'sessionArchive.restoreFailed': 'Could not unarchive this task.',
  'sessionArchive.terminal':
    'Unarchive this task to use its terminal. Git and files remain available for viewing.',

  // ── Conversation turn navigation ────────────────────────────────────────
  'turnNavigation.rail': 'Runs in this task',
  'turnNavigation.emptyPreview': 'No message text',
  'turnNavigation.turn': 'Run {turn}',
  'turnNavigation.attempt': 'Attempt {attempt}',
  'turnNavigation.jump': 'Go to run {turn}',
  'turnNavigation.backToBottom': 'Back to bottom',
  'turnNavigation.newContent': 'New content below',
  'turnNavigation.unavailable': 'That run could not be located.',
  'turnNavigation.state.queued': 'Queued',
  'turnNavigation.state.running': 'Running',
  'turnNavigation.state.needsReview': 'Completed',
  'turnNavigation.state.done': 'Done',
  'turnNavigation.state.failed': 'Failed',
  'turnNavigation.state.cancelled': 'Cancelled',

  'conversation.state.queued': 'Queued',
  'conversation.state.running': 'Running',
  'conversation.state.idle': 'Idle',
  'conversation.state.failed': 'Failed',
  'conversation.state.done': 'Done',
  'conversation.state.stopped': 'Stopped',
  'conversation.executionHistory': 'Execution history ({count})',
  'conversation.viewingExecution': 'Viewing execution {number}',
  'conversation.executionHistoryHint': 'Select a past execution to view its recorded activity.',
  'conversation.markdownImage': 'Image: {alt}',
  'conversation.markdownImageUntitled': 'Image',

  // ── Archived sessions ───────────────────────────────────────────────────
  'archive.title': 'Archived tasks',
  'archive.subtitle': 'Revisit past work or organize tasks you no longer need.',
  'archive.search': 'Search archived tasks',
  'archive.statusFilter': 'Filter by status',
  'archive.projectFilter': 'Filter by project',
  'archive.allStates': 'All statuses',
  'archive.allProjects': 'All projects',
  'archive.countOne': '1 task',
  'archive.count': '{count} tasks',
  'archive.archivedOn': 'Archived {date}',
  'archive.dateUnknown': 'Archive date unavailable',
  'archive.runningHint': 'Archiving does not stop execution.',
  'archive.unarchive': 'Unarchive',
  'archive.unarchiveSession': 'Unarchive {title}',
  'archive.unarchiving': 'Unarchiving…',
  'archive.unarchivedOne': '1 task returned to its original project',
  'archive.unarchived': '{count} tasks returned to their original projects',
  'archive.unarchiveFailed': 'Could not unarchive these tasks. Please try again.',
  'archive.undo': 'Undo',
  'archive.undone': 'Tasks archived again',
  'archive.undoFailed': 'Could not archive these tasks again. Please try again.',
  'archive.view': 'View',
  'archive.dismiss': 'Dismiss notification',
  'archive.projectActions': 'Actions for {project}',
  'archive.unarchiveGroup': 'Unarchive group ({count})',
  'archive.deleteGroup': 'Permanently delete group ({count})',
  'archive.deleteSession': 'Permanently delete {title}',
  'archive.deleteAll': 'Permanently delete all',
  'archive.deleteFiltered': 'Permanently delete filtered',
  'archive.deleteBusy': 'This task is preparing a fork. Try again after it finishes.',
  'archive.preparing': 'Collecting matching tasks…',
  'archive.prepareFailed':
    'Could not collect all matching tasks. No changes were made. Please try again.',
  'archive.deleteTitleOne': 'Permanently delete this task?',
  'archive.deleteTitle': 'Permanently delete {count} tasks?',
  'archive.noDeletableTitle': 'No tasks can be deleted yet',
  'archive.noDeletable': 'All matching tasks are preparing a fork. Try again after they finish.',
  'archive.bulkLimit':
    'Select at most {count} tasks at a time. Narrow your search or project and status filters, then try again.',
  'archive.scopeSession': 'Task: {title}',
  'archive.scopeAll': 'Scope: all archived tasks',
  'archive.scopeFiltered': 'Scope: current search and filters',
  'archive.scopeProject': 'Scope: archived tasks in {project}',
  'archive.scopeProjectFiltered':
    'Scope: matching archived tasks in {project}, with the current search and status filters',
  'archive.deleteCountOne': 'Permanently delete 1 task',
  'archive.deleteCount': 'Permanently delete {count} tasks',
  'archive.deleting': 'Deleting…',
  'archive.deleteFailed': 'Could not delete these tasks. Check your connection and try again.',
  'archive.forkInProgress': 'A selected task is being forked. Wait for the fork to finish.',
  'archive.sessionNotFound': 'A selected task is no longer available.',
  'archive.selectionChanged': 'The selection has changed. Review the refreshed list and try again.',
  'archive.deletedOne': '1 task deleted',
  'archive.deleted': '{count} tasks deleted',
  'archive.cancel': 'Cancel',
  'archive.close': 'Close',
  'archive.loading': 'Loading archived tasks…',
  'archive.loadFailed': 'Could not load archived tasks.',
  'archive.refreshFailed': 'Could not refresh the archive. Displayed counts may be out of date.',
  'archive.retry': 'Try again',
  'archive.noResults': 'No matching tasks',
  'archive.noResultsHint': 'Try a different keyword or adjust your project and status filters.',
  'archive.empty': 'No archived tasks yet',
  'archive.emptyHint': 'Tasks you archive will appear here, ready to revisit.',
  'archive.groupEmpty': 'No archived tasks remain in this project.',
  'archive.clearFilters': 'Clear filters',
  'archive.showing': 'Showing {count} of {total} tasks',
  'archive.order': 'Recently archived first',

  // ── Composer ────────────────────────────────────────────────────────────
  'composer.avatarAlt': 'Your Pokémon companion avatar',
  'composer.avatarDescription':
    'Your Pokémon stays the same while its habitat and orbiting badges reflect your recent work.',
  'composer.heading': 'What should the agent do?',
  'composer.subheading': 'Runs in an isolated sandbox.',
  'composer.subheadingFirstVisit':
    'Describe a task. The agent works on a copy of your repository in an isolated sandbox, and opens a pull request when you ask.',
  'composer.subheadingTemporary':
    'Describe a task. The agent works in an isolated sandbox that starts empty.',
  'composer.placeholder': 'Describe a task, e.g. “Add a dark-mode toggle to the settings page”',
  'composer.repository': 'Project',
  'composer.repositoryPlaceholder': 'Select project',
  'composer.repositorySearch': 'Search repositories…',
  'composer.repositoryEmpty': 'No repositories yet.',
  'composer.repositoryNoMatch': 'Nothing matches “{query}”.',
  'composer.repositoryMissing': 'A repository appears here once the GitHub App has access to it.',
  'composer.repositoryCreate': 'Create on GitHub',
  'composer.repositoryConfigure': 'Configure repository access',
  'composer.repositoryRefresh': 'Refresh',
  'composer.repositoryRefreshing': 'Refreshing…',
  'repositoryCreate.title': 'Create repository',
  'repositoryCreate.description':
    'Create a repository in your personal GitHub account before starting a task.',
  'repositoryCreate.name': 'Repository name',
  'repositoryCreate.repositoryDescription': 'Description (optional)',
  'repositoryCreate.visibility': 'Visibility',
  'repositoryCreate.private': 'Private',
  'repositoryCreate.privateDescription': 'Only you and people you grant access can see it.',
  'repositoryCreate.public': 'Public',
  'repositoryCreate.publicDescription': 'Anyone on the internet can see it.',
  'repositoryCreate.readme': 'A README is included so the repository is ready for your first task.',
  'repositoryCreate.cancel': 'Cancel',
  'repositoryCreate.close': 'Close repository dialog',
  'repositoryCreate.creating': 'Creating…',
  'repositoryCreate.failed': 'Could not create the repository.',
  'repositoryCreate.successTitle': 'Repository created',
  'repositoryCreate.accessNeeded':
    'Give the GitHub App access to this repository, then refresh to use it here.',
  'repositoryCreate.refresh': 'Refresh availability',
  'repositoryCreate.refreshFailed':
    'Repository created. Could not check availability; refresh to try again.',
  'repositoryCreate.notAvailable': 'This repository is not available to the GitHub App yet.',
  'composer.repositoryUnavailable':
    '{repo} is not available to you. Choose another repository, or configure repository access.',
  'composer.chooseRepository': 'Choose a project first',
  'composer.branch': 'Branch',
  'composer.agent': 'Agent',
  'composer.run': 'Run',
  'composer.starting': 'Starting…',
  'composer.runTitle': 'Run — ⏎ to send, ⇧⏎ for a new line',
  'composer.keyboardHint': 'Enter to run · Shift + Enter for a new line',
  'composer.workflowRepository': 'Choose a repository and branch, or Scratch for an empty sandbox.',
  'composer.workflowAgent': 'Select the coding agent and model you want to work with.',
  'composer.workflowReviewTitle': 'Review',
  'composer.workflowReview': 'Follow progress, review the changes, and continue the task.',
  'composer.loadConfigFailed': 'could not load config',
  'composer.startFailed': 'could not start the task',

  // ── Scratch, the project without a repository ──────────────────────────
  'temporaryWorkspace.name': 'Scratch',
  'temporaryWorkspace.option': 'Scratch',
  'temporaryWorkspace.optionHint':
    'Start without a repository. Files stay in this task’s workspace and are not saved to GitHub.',
  'temporaryWorkspace.deleteNotice':
    'This task has no repository, so its files are only in its workspace and are deleted with it. Download them first to keep them.',
  'temporaryWorkspace.connect': 'Connect GitHub to use a repository',
  'temporaryWorkspace.download': 'Download workspace',
  'temporaryWorkspace.downloading': 'Preparing download…',
  'temporaryWorkspace.downloadFailed': 'Could not download the workspace. {message}',

  // ── Composer commands ───────────────────────────────────────────────────
  'commands.title': 'Commands',
  'commands.goal': 'Goal',
  'commands.goalHint': 'Set or view the goal for a long-running task',

  // ── Composer attachments ────────────────────────────────────────────────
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
  'attach.mcpAdd': 'Add MCP',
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
  'plugins.title': 'Plugins',
  'plugins.description': 'Install {runtime} plugins when this task’s sandbox starts.',
  'plugins.dismiss': 'Dismiss plugin dialog',
  'plugins.plugin': 'Plugin',
  'plugins.package': 'npm package',
  'plugins.packageHint':
    'Use a package name, optionally with an exact version. The npm: prefix is optional.',
  'plugins.marketplace': 'Marketplace source',
  'plugins.marketplaceHint':
    'GitHub owner/repo or an HTTPS Git URL without credentials, query, or fragment.',
  'plugins.empty': 'No plugins selected.',
  'plugins.add': 'Add plugin',
  'plugins.remove': 'Remove',
  'plugins.removeNamed': 'Remove {name}',
  'plugins.done': 'Done',
  'plugins.manage': 'Manage plugins',
  'plugins.limit': 'Select up to {limit} plugins.',
  'plugins.invalidName':
    'Enter a plugin as name@marketplace, for example code-review@claude-plugins-official.',
  'plugins.invalidPackage':
    'Enter an npm package name, optionally with an exact version such as @scope/plugin@1.2.3.',
  'plugins.invalidCodexName':
    'Enter name@marketplace using letters, numbers, hyphens, and underscores. Codex plugin names cannot contain dots.',
  'plugins.invalidMarketplace':
    'Enter a GitHub owner/repo or an HTTPS Git URL without credentials, query, or fragment.',
  'plugins.duplicate': 'This plugin is already selected.',
  'plugins.sourceConflict': 'Plugins from the same marketplace must use the same source.',
  'plugins.unsupported':
    '{runtime} does not support plugins. Remove the selected plugins or choose a supported agent to start this task.',
  'plugins.incompatible':
    'Selected plugins do not match {runtime}. Remove them or choose the agent they were added for.',

  ...skillsEn,
  // ── Conversation goal ───────────────────────────────────────────────────
  // Everything here is the compact band above the message box and the `/goal`
  // command below it. There is no dialog, so there is no dialog copy.
  'goal.region': 'Current goal',
  'goal.options': 'Goal options',
  'goal.needsInput': 'Needs your input',
  'goal.objective': 'Objective',
  'goal.objectiveTooLong': 'An objective can be at most {max} characters.',
  // Rounds are a count, and a total only when the owner stated one themselves.
  // "1/10" for a goal nobody bounded reported a limit that did not exist.
  'goal.roundsRun': '{used} rounds run',
  'goal.roundsBounded': 'Rounds: {used} of at most {max}',
  'goal.active': 'In progress',
  'goal.activeWaiting': 'Waiting for next round',
  'goal.activeRepairing': 'Updating report',
  'goal.paused': 'Paused',
  'goal.pausedFork': 'Forked task — the goal will not continue on its own',
  'goal.pausedRunning': 'The round already running will finish; use Stop to end it now.',
  'goal.pauseHint': 'Stops the goal after the round in flight; use Stop to interrupt it now.',
  'goal.complete': 'Complete',
  'goal.completeReported': 'Reported complete by the agent.',
  'goal.pause': 'Pause',
  'goal.resume': 'Resume',
  'goal.edit': 'Edit goal',
  'goal.clear': 'Clear goal',
  'goal.actionFailed': 'Could not update the goal',
  'goal.commandFailed': 'Could not set the goal',
  // What each control does, said for a pointer rather than for a screen
  // reader: the name is the verb, the tooltip is the consequence.
  'goal.resumeHint': 'Continue the goal and queue its next round',
  'goal.editHint': 'Change the objective; the round in flight is left alone',
  'goal.clearHint': 'Remove the goal and stop future rounds; the task and its history stay',
  'goal.clearConfirm': 'Clear this goal? Future rounds stop; the task and its history stay.',
  // The one bound that exists is one the owner wrote, and nothing in the
  // product edits it. So Resume is what lifts it, and the band says so.
  'goal.limitResumeLifts':
    'Resuming continues without the {max}-round limit you set for this goal.',
  'goal.limitResumeLiftsHint': 'Resume without the round limit you set',
  // Editing happens on the band, so these are the buttons beside the words
  // rather than the footer of a dialog.
  'goal.editSave': 'Save',
  'goal.editSaving': 'Saving…',
  'goal.editCancel': 'Cancel',
  // `/goal` with nothing after it is not an objective. The composer asks for
  // the rest of the sentence instead of creating an empty goal or sending the
  // token to the model as prose.
  'goal.needsObjective': 'Add what “done” means — e.g. /goal make the unit tests pass',
  // Why a goal stopped, one phrase per reason the platform records.
  'goal.pauseUser': 'you paused it',
  'goal.pauseFork': 'this task was forked',
  'goal.pauseNeedsInput': 'the agent needs input from you',
  'goal.pauseRoundLimit': 'all rounds used',
  'goal.pauseExecutionFailed': 'a round failed',
  'goal.pauseCancelled': 'a round was cancelled',
  'goal.pauseReportInvalid': 'the completion report could not be read',
  'goal.pauseReportUnavailable': "the agent's final message could not be read",
  'goal.pauseRuntimeUnsupported': 'this task’s agent cannot report goal progress',
  'goal.pauseContextLost': 'the sandbox context was lost',
  'goal.pauseAccessDenied': 'the repository is no longer accessible',
  'goal.pauseQuotaUnavailable': 'the inference quota is unavailable',
  'goal.pauseSchedulingFailed': 'the next round could not be scheduled',
  'goal.pauseArchived': 'the task was archived',
  'goal.pauseUnknown': 'it stopped',
  // A goal round is the platform's own turn, not something the user typed.
  'goal.turnWork': 'Round {round} · automatic',
  'goal.turnRepair': 'Repair round',
  'goal.reportComplete': 'complete',
  'goal.reportNeedsInput': 'needs input',
  'goal.reportUnreadable': 'the report could not be read',

  'connect.titleTemporarilyUnavailable': 'GitHub is temporarily unavailable',
  'connect.titleRepositories': 'Give the GitHub App access to a repository',
  'connect.bodyRepositories':
    'GitHub is connected. Choose which repositories — your own or an organization’s — the agent may work on.',
  'connect.actionRepositories': 'Configure repository access',
  'connect.leaving': 'Opening GitHub…',
  'connect.bodyTemporarilyUnavailable':
    'Repository access will come back on its own. Try again in a minute.',

  // ── First visit ─────────────────────────────────────────────────────────
  ...gettingStartedEn,
  'firstRun.started':
    'The agent runs in the cloud and keeps going if you close this page. A blue dot appears next to the task when it finishes.',
  'firstRun.preparing':
    'Creating an isolated sandbox for this task. The first run is slower; later runs reuse it.',
  'firstRun.checkedOut':
    'Your repository is cloned into the sandbox. The agent only edits this copy.',
  'firstRun.workspaceCreated':
    'The sandbox starts from an empty folder. Nothing is cloned, and nothing is published.',
  'firstRun.doneTitle': 'Your first pull request is ready',
  'firstRun.doneBody':
    'Review it on GitHub; merging is up to you. Want changes? Reply below and ask the agent to push them to the PR.',

  // ── Pending message queue ───────────────────────────────────────────────
  'queue.region': 'Queued messages',
  'queue.countOne': '1 pending',
  'queue.countMany': '{count} pending',
  'queue.afterThisTurn': 'sent after this run',
  'queue.steerHint': '{keys} to add to this run',
  'queue.state.editing': 'Editing',
  'queue.state.refused': 'Not sent',
  'queue.state.sending': 'Adding',
  'queue.state.sendingTitle':
    'Goes in before its next tool call; if this run answers first, it starts the next run.',
  'queue.paused.stopped': 'Paused: stopped',
  'queue.paused.failed': 'Paused: the last run failed',
  'queue.paused.archived': 'Paused: archived',
  'queue.resume': 'Continue',
  'queue.resumeLabel': 'Continue sending queued messages',
  'queue.edit': 'Edit',
  'queue.editLabel': 'Edit queued message',
  'queue.delete': 'Delete',
  'queue.deleteLabel': 'Delete queued message',
  'queue.sendNow': 'Add to this run',
  'queue.sendNowLabel': 'Add to the run in progress',
  'queue.sendNowFiles':
    'A message with files starts a run of its own; it cannot join the run in progress.',
  'queue.notDelivered.turnEnded': 'The run just ended; this message goes next.',
  'queue.notDelivered.unreachable':
    'Could not reach the host of this run; it will be sent when the run ends.',
  'queue.notDelivered.other': 'The run did not take it; it will be sent when the run ends.',
  'queue.sendNowRefused.notRunning': 'This run is stopping; the message stays in line.',
  'queue.sendNowRefused.unsupported':
    'This task cannot take messages mid-run; it will be sent when the run ends.',
  'queue.save': 'Save',
  'queue.saving': 'Saving…',
  'queue.cancelEdit': 'Cancel',
  'queue.editHint': 'Held while you edit; nothing behind it is sent · ⏎ save · Esc cancel',
  'queue.emptyPrompt': 'A queued message cannot be empty.',
  'queue.conflict':
    'This message changed in another tab. The card shows the latest version; your text is kept here.',
  'queue.gone': 'This message was already sent or removed. Your text is kept here.',
  'queue.latest': 'Latest:',
  'queue.dismiss': 'Dismiss',
  'queue.removed': 'Message removed',
  'queue.attachmentsOne': '1 attachment',
  'queue.attachmentsMany': '{count} attachments',
  // ── Teams ───────────────────────────────────────────────────────────────
  ...teamsEn,
  // ── Shared ──────────────────────────────────────────────────────────────
  'ssh.description':
    'Let agents reach your own Linux servers with ssh, scp and rsync. The platform makes a key for each server; you add its public key to the server.',
  'ssh.risk':
    'An agent can read a server’s key and run any command its user may run. Use a separate low-privilege user.',
  'ssh.add': 'Add server',
  'ssh.empty': 'No servers yet.',
  'ssh.unconfigured':
    'SSH servers need the deployment’s credential encryption key. Ask an administrator.',
  'ssh.loadFailed': 'Could not load SSH servers.',
  'ssh.statusReady': 'Ready',
  'ssh.statusPending': 'Not checked',
  'ssh.statusFailed': 'Check failed',
  'ssh.check': 'Check connection',
  'ssh.manage': 'Manage',
  'ssh.edit': 'Edit',
  'ssh.rotate': 'New key',
  'ssh.delete': 'Delete',
  'ssh.deleteConfirm':
    'Delete {name}? Tasks lose access at once. Remove its key from the server’s ~/.ssh/authorized_keys too.',
  'ssh.deleted': '{name} deleted. Remove its key line from the server’s authorized_keys.',
  'ssh.formAddTitle': 'Add SSH server',
  'ssh.formEditTitle': 'Edit {name}',
  'ssh.name': 'Name',
  'ssh.nameHint': 'What the agent types after ssh, for example gpu',
  'ssh.address': 'Address',
  'ssh.addressHint': 'Host name or public IPv4 address',
  'ssh.port': 'Port',
  'ssh.username': 'Username',
  'ssh.note': 'Note for the agent (optional)',
  'ssh.notePlaceholder': 'For example: A100 box, data in /data',
  'ssh.reachChanged': 'Changing the address, port or username needs a new check.',
  'ssh.save': 'Save',
  'ssh.cancel': 'Cancel',
  'ssh.close': 'Close',
  'ssh.checkTitle': 'Check {name}',
  'ssh.stepInstall': '1. On the server, run this as {user}',
  'ssh.copy': 'Copy',
  'ssh.copied': 'Copied',
  'ssh.stepScan': '2. Read the server’s host key',
  'ssh.scan': 'Read host key',
  'ssh.scanning': 'Reading…',
  'ssh.addressFound': 'Address: {address}',
  'ssh.stepConfirm': '3. Confirm the fingerprint is the server’s',
  'ssh.fingerprintHint': 'On the server, run: {command}',
  'ssh.verify': 'Confirm and test login',
  'ssh.verifying': 'Logging in…',
  'ssh.verified': '{name} is ready. Turn it on for a task from the + menu.',
  'ssh.rotateHint':
    'Install the new key, then test it. The old key keeps working until the new one logs in; remove the old line afterwards.',
  'ssh.testNewKey': 'Test the new key',
} as const;

export type TranslationKey = keyof typeof en;
