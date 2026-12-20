import type { AgentPluginInputApi } from '@/lib/api/agents';
import { readDraftPlugins } from '@/lib/pluginConfiguration';
import type { ComposerMode } from './providedModels';
import { updateStoredComposerDraft } from './useComposerDraft';

/** What New task keeps of an unsent task between visits. */
interface NewTaskDraft {
  task: string;
  repo: string;
  /**
   * The mode the owner switched to. Missing when they did not, and the
   * composer follows their default model's source.
   */
  mode?: ComposerMode;
  runtime: string;
  /**
   * The model the owner picked in this composer, or empty. Never the model
   * shown: one the server filled in is resolved again on the next visit.
   */
  chosenModel: string;
  /** The connection `chosenModel` was picked from, or empty: a pick that cannot run. */
  chosenModelConnectionId: string;
  effort: string;
  branch: string;
  plugins: AgentPluginInputApi[];
}

/** What a task that can take no more messages hands the New task that continues it. */
export interface CarriedTask {
  repo: string;
  runtime: string;
  chosenModel: string;
  chosenModelConnectionId: string;
  effort: string;
  branch: string;
}

/**
 * Put a task's repository, branch, agent, model and reasoning level in New
 * task's saved draft, for the next visit to open with. The owner's unsent
 * text and plugins stay; the mode follows the carried model's source.
 */
export function carryIntoNewTask(userId: string, carried: CarriedTask): void {
  // `TaskComposer`'s own draft, which it reads with `readNewTaskDraft`.
  updateStoredComposerDraft(userId, 'new-task', (saved) => {
    const kept = readNewTaskDraft(saved);
    return JSON.stringify({ task: kept?.task ?? '', plugins: kept?.plugins ?? [], ...carried });
  });
}

export function readNewTaskDraft(value: string): NewTaskDraft | null {
  try {
    const saved: unknown = JSON.parse(value);
    if (!saved || typeof saved !== 'object') return null;
    const record = saved as Record<string, unknown>;
    const fields = [
      'task',
      'repo',
      'runtime',
      'chosenModel',
      'chosenModelConnectionId',
      'effort',
      'branch',
    ] as const;
    if (!fields.every((field) => typeof record[field] === 'string')) return null;
    const plugins = readDraftPlugins(record.plugins);
    if (plugins === null) return null;
    const draft = saved as NewTaskDraft;
    // A source with no model picked from it is no pick.
    const chosenModelConnectionId = draft.chosenModel ? draft.chosenModelConnectionId : '';
    const mode =
      record.mode === 'models' || record.mode === 'subscription' ? record.mode : undefined;
    return { ...draft, mode, chosenModelConnectionId, plugins };
  } catch {
    return null;
  }
}
