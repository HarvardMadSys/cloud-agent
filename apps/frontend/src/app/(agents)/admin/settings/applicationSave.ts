// Today's save of the application settings, for the parts that change values. It refuses every
// change once anything was saved since the last read, so this reads again and tells whether that
// was one of the reviewed values. The step that lets the server say so deletes this file.
import type { Change, Conflict, Save, SaveOutcome } from '@/components/features/admin/values/types';
import { sameValue } from '@/components/features/admin/values/words';
import type { AdminSettingValue, AgentAdminSettings } from '@/lib/api/adminSettings';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import { APPLICATION } from './applicationFields';

/** How often others may save meanwhile before the administrator is asked to try again. */
const TRIES = 5;

export interface ApplicationStore {
  /** The settings on screen, and those saved now. */
  current: () => Promise<AgentAdminSettings>;
  readAgain: () => Promise<AgentAdminSettings>;
  /** Saves `values`, null for a default, unless something was saved since `revision`. */
  send: (
    values: Record<string, AdminSettingValue | null>,
    revision: number,
  ) => Promise<AgentAdminSettings>;
}

/** The changes whose saved value is neither what the administrator saw nor what they want. */
function conflictsIn(changes: Change[], settings: AgentAdminSettings): Conflict[] {
  return changes.flatMap(({ key, from, to }) => {
    const definition = settings.definitions.find((one) => one.key === key);
    if (!definition) return [];
    const { secret, default: usual } = definition;
    const value = secret ? settings.secret_configured[key] : (settings.values[key] ?? usual);
    // A secret that is set may be another one than was meant.
    const wanted = secret ? to === null && !value : sameValue(value, to ?? usual);
    return wanted || sameValue(value, from) ? [] : [{ document: APPLICATION, key, value }];
  });
}

function outcomeOf(cause: unknown): SaveOutcome {
  const message = getErrorMessage(cause);
  const key = cause instanceof APIError ? cause.details?.setting : undefined;
  return typeof key === 'string'
    ? { refused: [{ document: APPLICATION, key, message }] }
    : { failed: message };
}

export function applicationSave({ current, readAgain, send }: ApplicationStore): Save {
  return async (changes) => {
    const values = Object.fromEntries(
      // A list is no application setting yet.
      changes.map(({ key, to }) => [key, to as AdminSettingValue | null]),
    );
    try {
      let settings = await current();
      for (let tries = 0; tries < TRIES; tries += 1) {
        const conflicts = conflictsIn(changes, settings);
        if (conflicts.length) return { conflicts };
        try {
          const { revision } = await send(values, settings.revision);
          return { saved: [{ document: APPLICATION, revision }] };
        } catch (cause) {
          if (!(cause instanceof APIError) || cause.statusCode !== 409) throw cause;
          const now = await readAgain();
          // Nothing else was saved, so the refusal has another reason, which it names.
          if (now.revision === settings.revision) throw cause;
          settings = now;
        }
      }
      return { failed: 'Others are saving settings at the same time. Try again.' };
    } catch (cause) {
      return outcomeOf(cause);
    }
  };
}
