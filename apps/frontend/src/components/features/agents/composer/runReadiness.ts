import type { AgentConfigApi } from '@/lib/api/agents';
import { isNamedProject } from '@/lib/temporaryWorkspace';
import type { EnvironmentSelection } from '../environment/EnvironmentPicker';
import { canRunInRepository } from './repositoryChoice';

/** What New task's Run waits for. */
export interface RunInputs {
  config: AgentConfigApi | null;
  repo: string;
  /** The config is being read again. */
  configRefreshing: boolean;
  task: string;
  /** A create, or a `/goal` command's, is on its way. */
  starting: boolean;
  environmentStatus: 'loading' | 'ready' | 'error';
  environmentSelection: EnvironmentSelection | null;
  uploading: boolean;
  pluginsBlocked: boolean;
  runtime: string;
  model: string;
}

/**
 * Whether Run can start a task now. `busy` holds the controls while a task starts or the
 * repository's environments load; `missingRepository` is the one choice Run asks for.
 */
export function runReadiness({
  config,
  repo,
  configRefreshing,
  task,
  starting,
  environmentStatus,
  environmentSelection,
  uploading,
  pluginsBlocked,
  runtime,
  model,
}: RunInputs) {
  const busy = starting || Boolean(repo && environmentStatus === 'loading');
  const missingRepository = config?.github_connected === true && !repo;
  const canRun =
    canRunInRepository(config, repo, configRefreshing) &&
    task.trim().length > 0 &&
    !busy &&
    !(repo && !isNamedProject(repo) && !environmentSelection && environmentStatus !== 'error') &&
    // A file still in flight has no id yet: running now would queue a job without the attachment.
    !uploading &&
    !pluginsBlocked &&
    Boolean(repo && runtime && model);
  return { busy, missingRepository, canRun };
}
