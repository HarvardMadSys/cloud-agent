import type { AgentPluginInputApi } from '@/lib/api/agents';
import { readDraftPlugins } from '@/lib/pluginConfiguration';
import type { ComposerMode } from './providedModels';

/** What New task keeps of an unsent task between visits. */
interface NewTaskDraft {
  task: string;
  repo: string;
  /**
   * The mode the owner switched to, if they did; otherwise the composer
   * follows their default model's source. Missing from older drafts.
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
