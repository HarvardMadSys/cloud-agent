import { describe, expect, it, vi } from 'vitest';
import type { TranslationKey } from '@/lib/i18n/translate';
import { changedModelChips } from './MessageControls';

type Settings = Parameters<typeof changedModelChips>[0];

const settings = (over: Partial<Settings> = {}) =>
  ({
    modelPicker: { value: 'one', optionLabels: { one: 'Model One', two: 'Model Two' } },
    inherited: { model: 'one', modelConnectionId: null, reasoningEffort: 'high' },
    choice: { model: 'one', connectionId: null },
    effort: 'high',
    effortDropped: '',
    setChosenModel: vi.fn(),
    setChosenEffort: vi.fn(),
    ...over,
  }) as unknown as Settings;
const t = ((key: TranslationKey) => key) as Parameters<typeof changedModelChips>[1];

describe('the model and level over a phone’s message', () => {
  it('are not there while they are the last turn’s', () => {
    expect(changedModelChips(settings(), t)).toEqual([]);
  });

  it('name another model and level, and go back to the last turn’s', () => {
    const chosen = settings({
      modelPicker: { value: 'two', optionLabels: { two: 'Model Two' } } as never,
      choice: { model: 'two', connectionId: null },
      effort: 'low',
    });
    const [model, level] = changedModelChips(chosen, t);
    expect(model.value).toBe('Model Two');
    model.onRemove?.();
    level.onRemove?.();
    expect(chosen.setChosenModel).toHaveBeenCalledWith(null);
    expect(chosen.setChosenEffort).toHaveBeenCalledWith(null);
  });

  it('have no cross on a level that the chosen model lacks', () => {
    const [level] = changedModelChips(settings({ effort: '', effortDropped: 'high' }), t);
    expect(level.key).toBe('effort');
    expect(level.onRemove).toBeUndefined();
  });
});
