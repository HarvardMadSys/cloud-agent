import type { AgentPluginInputApi } from '@/lib/api/agents';
import { readDraftPlugins } from '@/components/features/agents/pluginConfiguration';
import type { ComposerMode } from '@/components/features/agents/models/providedModels';
import { TASK_DRAFTS, updateStoredComposerDraft, type DraftPlace } from './useComposerDraft';

/** What New task keeps of an unsent task between visits. */
interface NewTaskDraft {
  task: string;
  repo: string;
  /** `repo` is empty as the repository asked for had to go. */
  repoLost?: boolean;
  /**
   * The mode the owner switched to; without one the composer follows their default model's source.
   */
  mode?: ComposerMode;
  runtime: string;
  /**
   * The model the owner picked, or empty. Never one the server filled in: that is resolved again on
   * the next visit.
   */
  chosenModel: string;
  /** The connection `chosenModel` was picked from, or empty: a pick that cannot run. */
  chosenModelConnectionId: string;
  effort: string;
  branch: string;
  plugins: AgentPluginInputApi[];
}

/** What a task that can take no more messages hands the New task that continues it. */
interface CarriedTask {
  repo: string;
  runtime: string;
  chosenModel: string;
  chosenModelConnectionId: string;
  effort: string;
  branch: string;
}

/**
 * Put a task's settings in New task's saved draft, for the next visit to open with. The owner's
 * unsent text and plugins stay.
 */
export function carryIntoNewTask(userId: string, carried: CarriedTask): void {
  updateStoredComposerDraft(userId, 'new-task', (saved) => {
    const kept = readNewTaskDraft(saved);
    return JSON.stringify({ task: kept?.task ?? '', plugins: kept?.plugins ?? [], ...carried });
  });
}

const newTaskText = (value: string) => readNewTaskDraft(value)?.task ?? '';

/** New task's draft: its text and its choices in one. */
export const NEW_TASK_DRAFT: DraftPlace = {
  ...TASK_DRAFTS,
  text: newTaskText,
  putBack: (held, since) => {
    if (!since) return held;
    if (newTaskText(since)) return since;
    return JSON.stringify({ ...(JSON.parse(since) as object), task: newTaskText(held) });
  },
};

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
    const repoLost = record.repoLost === true || undefined;
    return { ...draft, repoLost, mode, chosenModelConnectionId, plugins };
  } catch {
    return null;
  }
}
