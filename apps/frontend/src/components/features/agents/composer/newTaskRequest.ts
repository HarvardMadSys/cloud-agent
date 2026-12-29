import type {
  AgentPluginInputApi,
  CreateAgentJobRequest,
  GoalInputApi,
  McpBindingInputApi,
} from '@/lib/api/agents';
import type { SelectedSkillApi } from '@/lib/api/skills';
import { namedProjectId } from '@/lib/temporaryWorkspace';
import type { EnvironmentSelection } from '../environment/useEnvironmentChoice';

/** What the new-task composer holds that its create request names. */
export interface NewTaskChoices {
  temporary: boolean;
  repo: string;
  /** `null` while the skill selection is the account's defaults, untouched. */
  chosenSkills: SelectedSkillApi[] | null;
  attachments: { ids: number[] };
  mcp: { bindings: McpBindingInputApi[] };
  ssh: { serverIds: string[] };
  plugins: AgentPluginInputApi[];
  runtime: string;
  requestFields: { model: string; model_connection_id?: string };
  /** `''` when no branch is chosen. */
  branch: string;
  environmentSelection: EnvironmentSelection | null;
  /** `''` is Auto. */
  effort: string;
}

function targetHead(temporary: boolean, repo: string, projectId: string | null) {
  if (projectId) return { project_id: projectId };
  // Null starts a temporary workspace; the server pins its empty base.
  return { repo: temporary ? null : repo };
}

function targetTail(
  projectId: string | null,
  branch: string,
  environmentSelection: EnvironmentSelection | null,
) {
  if (projectId) return {};
  return {
    // The platform pins the ref to a commit at creation.
    ...(branch ? { base_ref: branch } : {}),
    ...(environmentSelection ?? {}),
  };
}

/** Exactly what the controls show; a command changes only the prompt and the goal. */
export function newTaskRequest(
  {
    temporary,
    repo,
    chosenSkills,
    attachments,
    mcp,
    ssh,
    plugins,
    runtime,
    requestFields,
    branch,
    environmentSelection,
    effort,
  }: NewTaskChoices,
  prompt: string,
  goal?: GoalInputApi,
): CreateAgentJobRequest {
  const projectId = namedProjectId(repo);
  return {
    ...targetHead(temporary, repo, projectId),
    task_prompt: prompt,
    // Omitted, the server resolves the account's defaults, so retries are independent of library
    // edits.
    ...(chosenSkills !== null ? { skill_ids: chosenSkills.map((skill) => skill.id) } : {}),
    ...(attachments.ids.length ? { attachment_ids: attachments.ids } : {}),
    // Omitted gives the task no servers: connecting one and letting a task call it are separate
    // choices.
    ...(mcp.bindings.length ? { mcp_bindings: mcp.bindings } : {}),
    ...(ssh.serverIds.length ? { ssh_server_ids: ssh.serverIds } : {}),
    ...(plugins.length ? { plugins } : {}),
    ...(goal ? { goal } : {}),
    runtime,
    ...requestFields,
    ...targetTail(projectId, branch, environmentSelection),
    ...(effort ? { reasoning_effort: effort } : {}),
  };
}
