// Plain names for what the service records of a startup. A name that this release does not know is
// shown as it was recorded.

import type { StatusTone } from '@/components/ui/StatusText';
import type { StartupState } from '@/lib/api/adminStartups';

import { STARTUP_PATH_NAMES } from '../present';

/** In `cloud_agent_shared/trajectory/stages.py`. */
const STAGE_NAMES: Record<string, string> = {
  startup: 'Whole startup',
  claim: 'Taking the turn',
  clone: 'Cloning the repository',
  // The runner's, in the order they run.
  preflight: 'Checking the server',
  handover: 'Handing the turn over',
  validate: 'Checking the turn',
  reserve: 'Reserving the sandbox',
  supervisor_acquire: 'Getting the sandbox',
  sandbox_running: 'Reporting the sandbox as running',
  terminal_suspend: 'Pausing terminals',
  initial_archive_status: 'Looking for saved files',
  workspace_reset: 'Clearing the workspace',
  checkout: 'Checking out the code',
  source_wait: 'Waiting for the clone',
  source_import: 'Copying the code in',
  workspace_permissions: 'Setting file permissions',
  native_workspace_resume: 'Reopening the workspace',
  uploads: 'Copying uploads in',
  initial_archive: 'Saving the first files',
  runtime_preflight: 'Checking the agent’s version',
  agent_network: 'Checking the network',
  environment: 'Running the setup scripts',
  terminal_resume: 'Resuming terminals',
  resident_start: 'Starting the agent',
  sign_in_wait: 'Waiting for a sign-in',
  prompt_admission: 'Admitting the turn',
  prompt_dispatch: 'Sending the prompt',
  // The Sandbox Manager's. The runner runs the last three too.
  host_rules: 'Setting network rules',
  container_create: 'Creating the container',
  group_network_wait: 'Waiting to connect the network',
  group_network: 'Connecting the network',
  container_start: 'Starting the container',
  guest_network_check: 'Checking the sandbox’s network',
  host_rules_recheck: 'Checking the network rules again',
  cli_spawn: 'Starting the agent’s process',
  network_ensure: 'Making sure of the network',
  guest_network_sync: 'Updating the network settings',
  guest_network_read: 'Reading the network settings',
};

export function startupStageName(name: string | null): string {
  return name === null ? 'Unknown stage' : (STAGE_NAMES[name] ?? name);
}

/** The runner's stages that call the Sandbox Manager, which runs the stages inside them. */
const MANAGER_CALLS = new Set<string | null>(['supervisor_acquire', 'resident_start']);
export const callsSandboxManager = (stage: string | null) => MANAGER_CALLS.has(stage);

/** What the start had to do for a running agent, inside a line. */
export const pathWords = (path: string) => STARTUP_PATH_NAMES[path] ?? path;

/** The same as a name of its own. */
export function pathName(path: string | null): string {
  if (path === null) return 'Path not recorded';
  const words = pathWords(path);
  return words === path ? path : `${words.charAt(0).toUpperCase()}${words.slice(1)}`;
}

export const STATE_NAMES: Record<StartupState, string> = {
  open: 'Under way',
  done: 'Done',
  failed: 'Failed',
  stopped: 'Stopped',
  lost: 'Cut off',
};

export const STATE_TONES: Record<Exclude<StartupState, 'done'>, StatusTone> = {
  open: 'info',
  failed: 'error',
  stopped: 'neutral',
  lost: 'error',
};

export const STATE_NOTES: Record<StartupState, string> = {
  open: 'It has not ended yet.',
  done: 'The prompt reached the agent.',
  failed: 'It ended before the prompt reached the agent.',
  stopped: 'It was stopped before the prompt reached the agent.',
  lost: 'It never ended: its process died, or its server stopped reporting.',
};

type Action = 'container_action' | 'resident_action' | 'workspace_action';

const NOT_KNOWN = { unknown: 'Not known' };

/** What a startup did to each part of the sandbox. */
export const ACTIONS: { key: Action; label: string; names: Record<string, string> }[] = [
  {
    key: 'container_action',
    label: 'Container',
    names: { create: 'Created', start: 'Started again', reuse: 'Already running', ...NOT_KNOWN },
  },
  {
    key: 'resident_action',
    label: 'Agent process',
    names: {
      new: 'Started',
      resume: 'Started with its session',
      reuse: 'Already running',
      ...NOT_KNOWN,
    },
  },
  {
    key: 'workspace_action',
    label: 'Workspace',
    names: {
      prepare: 'Prepared',
      keep_prepared: 'Prepared by an earlier run',
      base_import: 'Kept, with its base commit added',
      reuse: 'Kept',
    },
  },
];
