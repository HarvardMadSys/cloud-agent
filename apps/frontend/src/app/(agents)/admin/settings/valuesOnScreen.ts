import type { ValueReader } from '@/components/features/admin/values/useValueEditor';

// The values of the settings as the page on screen has them, with what is not saved. The search of
// the console, which is drawn outside that page, goes by them as the page does.

let reader: ValueReader | null = null;

/** While the settings are on screen. Returns what takes it back. */
export function provideValuesOnScreen(valueOf: ValueReader): () => void {
  reader = valueOf;
  return () => {
    if (reader === valueOf) reader = null;
  };
}

/** Undefined where no settings are on screen, or not this one. */
export const valueOnScreen: ValueReader = (setting) => reader?.(setting);
