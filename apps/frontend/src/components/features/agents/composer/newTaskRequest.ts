import type {
  AgentPluginInputApi,
  CreateAgentJobRequest,
  GoalInputApi,
  McpBindingInputApi,
} from '@/lib/api/agents';
import type { SelectedSkillApi } from '@/lib/api/skills';
import type { EnvironmentSelection } from '../environment/EnvironmentPicker';

/** What the new-task composer holds that its create request names. */
export interface NewTaskChoices {
  /** The temporary workspace is chosen, which names no repository. */
  temporary: boolean;
  repo: string;
  /** `null` while the skill selection is the account's defaults, untouched. */
  chosenSkills: SelectedSkillApi[] | null;
  attachments: { ids: number[] };
  mcp: { bindings: McpBindingInputApi[] };
  ssh: { serverIds: string[] };
  plugins: AgentPluginInputApi[];
  runtime: string;
  /** The model, and its connection when it has one. */
  requestFields: { model: string; model_connection_id?: string };
  /** `''` when no branch is chosen. */
  branch: string;
  environmentSelection: EnvironmentSelection | null;
  /** `''` is Auto. */
  effort: string;
}

/**
 * Exactly what the controls show. That this needs saying is the bug it
 * replaced: the old composer displayed one thing and queued another.
 *
 * The prompt and the goal are the only things a command changes; everything
 * else — the repository, the branch, the harness, the model, the skills, the
 * uploads — is what the owner chose on this screen, and rides both paths.
 */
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
  return {
    // Null starts a temporary workspace; the server pins its empty base.
    repo: temporary ? null : repo,
    task_prompt: prompt,
    // Defaults are resolved by the server. Only an explicit picker change
    // belongs in the request, so retries are independent of library edits.
    ...(chosenSkills !== null ? { skill_ids: chosenSkills.map((skill) => skill.id) } : {}),
    // Staged uploads, named by id; none attached sends none.
    ...(attachments.ids.length ? { attachment_ids: attachments.ids } : {}),
    // Omitted gives the task no servers at all, which is the right default:
    // connecting a server and letting a task call it are separate choices.
    ...(mcp.bindings.length ? { mcp_bindings: mcp.bindings } : {}),
    // Likewise: an SSH server is reachable only from chats that turned it on.
    ...(ssh.serverIds.length ? { ssh_server_ids: ssh.serverIds } : {}),
    ...(plugins.length ? { plugins } : {}),
    // The completion condition rides the first message, so the first turn
    // is already working toward it rather than learning about it later.
    ...(goal ? { goal } : {}),
    runtime,
    // The model with its source: the owner's own connection or a provided one.
    ...requestFields,
    // Sent as a ref; the platform pins it to a commit at creation, because
    // a branch moves and the publisher applies onto a fixed one.
    ...(branch ? { base_ref: branch } : {}),
    ...(environmentSelection ?? {}),
    // Whatever the control shows is what is sent. Empty only when the
    // pair offers no control at all, and then there is nothing to say.
    ...(effort ? { reasoning_effort: effort } : {}),
  };
}
