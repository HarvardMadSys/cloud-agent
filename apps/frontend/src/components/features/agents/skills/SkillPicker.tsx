'use client';

import { Switch } from '@/components/ui/Switch';
import type { SkillLimits } from '@/lib/skillLimits';

import { getErrorMessage } from '@/lib/utils/errors';

import { useState, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { useRead, type Read } from '@/components/providers/useRead';
import { Button } from '@/components/ui/Button';
import type { SelectedSkillApi, SkillSummaryApi } from '@/lib/api/skills';
import { skills as skillsRead } from '../composerReads';
import { SkillErrorMessage } from './SkillDialog';
import { SkillSelectionFrame } from './SkillSelectionFrame';

const NONE: SkillSummaryApi[] = [];

function phaseOf({ data, error }: Pick<Read<unknown>, 'data' | 'error'>, selected: unknown) {
  if (error !== null) return 'error';
  return data !== null && selected !== null ? 'ready' : 'loading';
}

export function SkillSelectionDialog({
  selected,
  onApply,
  onClose,
  limits,
  returnFocus,
}: {
  /** From /config; until it answers, only the server bounds a selection. */
  limits?: SkillLimits;
  /** Null until it is known. */
  selected: SelectedSkillApi[] | null;
  onApply: (skills: SelectedSkillApi[]) => void;
  onClose: () => void;
  /** The menu item that opened it is gone by then. */
  returnFocus?: RefObject<HTMLElement>;
}) {
  const t = useT();
  const read = useRead(skillsRead, []);
  const skills = read.data ?? NONE;
  /** The switches that were pressed. The others follow `selected`, which can change meanwhile. */
  const [pressed, setPressed] = useState<ReadonlyMap<number, boolean>>(new Map());
  const before: SelectedSkillApi[] = selected ?? NONE;
  const isOn = ({ id }: SelectedSkillApi) =>
    pressed.get(id) ?? before.some((skill) => skill.id === id);
  const available = new Set(skills.map((skill) => skill.id));
  const missing = before.filter((skill) => !available.has(skill.id));
  const listed = [...skills, ...missing];
  const selectedBytes = skills.reduce(
    (total, skill) => total + (isOn(skill) ? (skill.instruction_bytes ?? 0) : 0),
    0,
  );
  const oversized = limits !== undefined && selectedBytes > limits.max_selection_bytes;
  const maxSelected = limits?.max_selected;
  const tooMany = maxSelected !== undefined && listed.filter(isOn).length > maxSelected;
  const phase = phaseOf(read, selected);
  const applicable = phase === 'ready' && !missing.some(isOn) && !oversized && !tooMany;
  return (
    <SkillSelectionFrame
      phase={phase}
      onClose={onClose}
      onApply={applicable ? () => onApply(skills.filter(isOn)) : undefined}
      returnFocus={returnFocus}
      notes={
        <>
          {tooMany ? (
            <SkillErrorMessage message={t('skills.atMost', { limit: maxSelected })} />
          ) : null}
          {oversized ? <SkillErrorMessage message={t('skills.oversized')} /> : null}
        </>
      }
    >
      {phase === 'error' ? (
        <>
          <SkillErrorMessage key={read.failures} message={getErrorMessage(read.error)} />
          <Button busy={read.refreshing} onClick={() => void read.refresh()} className="mt-3">
            {t('skills.tryAgain')}
          </Button>
        </>
      ) : (
        <div className="divide-y divide-gray-100 dark:divide-white/5">
          {listed.map((skill) => (
            <div key={skill.id} className="flex items-center justify-between gap-4 py-1.5">
              <div className="min-w-0">
                <span
                  className="block truncate text-sm font-medium text-foreground"
                  title={skill.name}
                >
                  {skill.name}
                </span>
                {!available.has(skill.id) ? (
                  <span className="mt-0.5 block text-xs text-secondary">{t('skills.removed')}</span>
                ) : null}
              </div>
              <Switch
                aria-label={skill.name}
                title={skill.name}
                checked={isOn(skill)}
                onChange={(on) => setPressed((old) => new Map(old).set(skill.id, on))}
              />
            </div>
          ))}
          {!listed.length ? (
            <p className="py-5 text-sm text-secondary">{t('skills.empty')}</p>
          ) : null}
        </div>
      )}
    </SkillSelectionFrame>
  );
}
