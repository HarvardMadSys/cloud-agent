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

/** That the list could not be read, over the last one where there is one. */
function Unread({ read }: { read: Read<SkillSummaryApi[]> }) {
  const t = useT();
  if (read.error === null) return null;
  return (
    <div className={read.data ? 'mb-3' : undefined}>
      <SkillErrorMessage key={read.failures} message={getErrorMessage(read.error)} />
      <Button busy={read.refreshing} onClick={() => void read.refresh()} className="mt-3">
        {t('skills.tryAgain')}
      </Button>
    </div>
  );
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
  selected: SelectedSkillApi[];
  onApply: (skills: SelectedSkillApi[]) => void;
  onClose: () => void;
  /** The menu item that opened it is gone by then. */
  returnFocus?: RefObject<HTMLElement>;
}) {
  const t = useT();
  const read = useRead(skillsRead, []);
  const skills = read.data ?? NONE;
  const [checked, setChecked] = useState(() => new Set(selected.map((skill) => skill.id)));
  const available = new Set(skills.map((skill) => skill.id));
  const missing = selected.filter((skill) => !available.has(skill.id));
  const listed = [...skills, ...missing];
  const selectedBytes = skills.reduce(
    (total, skill) => total + (checked.has(skill.id) ? (skill.instruction_bytes ?? 0) : 0),
    0,
  );
  const oversized = limits !== undefined && selectedBytes > limits.max_selection_bytes;
  const maxSelected = limits?.max_selected;
  // Of the rows on screen: one that a newer list no longer has may still be checked.
  const chosen = listed.filter((skill) => checked.has(skill.id));
  const tooMany = maxSelected !== undefined && chosen.length > maxSelected;
  const invalid = missing.some((skill) => checked.has(skill.id));
  const applicable = read.data !== null && !invalid && !oversized && !tooMany;
  return (
    <SkillSelectionFrame
      phase={read.loading ? 'loading' : read.data ? 'ready' : 'error'}
      onClose={onClose}
      onApply={
        applicable ? () => onApply(skills.filter((skill) => checked.has(skill.id))) : undefined
      }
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
      <Unread read={read} />
      {read.data ? (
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
                checked={checked.has(skill.id)}
                onChange={(enabled) =>
                  setChecked((old) => {
                    const next = new Set(old);
                    if (enabled) next.add(skill.id);
                    else next.delete(skill.id);
                    return next;
                  })
                }
              />
            </div>
          ))}
          {!listed.length ? (
            <p className="py-5 text-sm text-secondary">{t('skills.empty')}</p>
          ) : null}
        </div>
      ) : null}
    </SkillSelectionFrame>
  );
}
