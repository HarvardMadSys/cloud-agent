'use client';

import type { SkillLimits } from '@/lib/skillLimits';

import { getErrorMessage } from '@/lib/utils/errors';

import Link from 'next/link';
import { useEffect, useState, type RefObject } from 'react';
import { useLocale } from '@/components/providers';
import { listSkills, type SelectedSkillApi, type SkillSummaryApi } from '@/lib/api/skills';
import {
  SkillDialog,
  SkillErrorMessage,
  SkillSwitch,
  SKILL_BUTTON,
  SKILL_PRIMARY,
} from './SkillDialog';

/**
 * The selection surface itself, separate from any one button that opens it.
 *
 * New tasks and follow-ups both reach this dialog through the plus menu.
 */
export function SkillSelectionDialog({
  selected,
  onApply,
  onClose,
  limits,
  returnFocus,
}: {
  /** What /config advertises; until it answers, only the server bounds a selection. */
  limits?: SkillLimits;
  selected: SelectedSkillApi[];
  onApply: (skills: SelectedSkillApi[]) => void;
  onClose: () => void;
  /** Where focus goes on close: the menu item that opened it is gone by then. */
  returnFocus?: RefObject<HTMLElement>;
}) {
  const { t, locale } = useLocale();
  const [skills, setSkills] = useState<SkillSummaryApi[]>([]);
  const [checked, setChecked] = useState(() => new Set(selected.map((skill) => skill.id)));
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let current = true;
    setLoading(true);
    setError(null);
    listSkills()
      .then((rows) => {
        if (current) setSkills(rows);
      })
      .catch((cause) => {
        if (current) setError(getErrorMessage(cause));
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [retry]);
  const available = new Set(skills.map((skill) => skill.id));
  const missing = selected.filter((skill) => !available.has(skill.id));
  const selectedBytes = skills.reduce(
    (total, skill) => total + (checked.has(skill.id) ? (skill.instruction_bytes ?? 0) : 0),
    0,
  );
  const oversized = limits !== undefined && selectedBytes > limits.max_selection_bytes;
  const maxSelected = limits?.max_selected;
  const tooMany = maxSelected !== undefined && checked.size > maxSelected;
  const invalid = missing.some((skill) => checked.has(skill.id));
  return (
    <SkillDialog
      title={t('skills.title')}
      description={t('skills.forThisConversation')}
      onClose={onClose}
      dismissLabel={t('skills.dismiss')}
      lang={locale}
      returnFocus={returnFocus}
      footer={
        <>
          <Link
            href="/settings/plugins"
            className="mr-auto text-sm text-gray-500 underline dark:text-gray-400"
          >
            {t('skills.manage')}
          </Link>
          <button type="button" onClick={onClose} className={SKILL_BUTTON}>
            {t('skills.cancel')}
          </button>
          <button
            type="button"
            disabled={loading || !!error || invalid || oversized || tooMany}
            onClick={() => onApply(skills.filter((skill) => checked.has(skill.id)))}
            className={SKILL_PRIMARY}
          >
            {t('skills.apply')}
          </button>
        </>
      }
    >
      {loading ? (
        <p role="status" className="py-5 text-sm text-gray-500 dark:text-gray-400">
          {t('skills.loading')}
        </p>
      ) : error ? (
        <>
          <SkillErrorMessage message={error} />
          <button
            type="button"
            onClick={() => setRetry((value) => value + 1)}
            className={`${SKILL_BUTTON} mt-3`}
          >
            {t('skills.tryAgain')}
          </button>
        </>
      ) : (
        <div className="divide-y divide-gray-100 dark:divide-white/5">
          {[...skills, ...missing].map((skill) => (
            <div key={skill.id} className="flex items-center justify-between gap-4 py-3">
              <div className="min-w-0">
                <span
                  className="block truncate text-sm font-medium text-gray-900 dark:text-gray-100"
                  title={skill.name}
                >
                  {skill.name}
                </span>
                {!available.has(skill.id) ? (
                  <span className="mt-0.5 block text-xs text-gray-500 dark:text-gray-400">
                    {t('skills.removed')}
                  </span>
                ) : null}
              </div>
              <SkillSwitch
                label={skill.name}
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
          {!skills.length && !missing.length ? (
            <p className="py-5 text-sm text-gray-500 dark:text-gray-400">{t('skills.empty')}</p>
          ) : null}
        </div>
      )}
      {tooMany ? <SkillErrorMessage message={t('skills.atMost', { limit: maxSelected })} /> : null}
      {oversized ? <SkillErrorMessage message={t('skills.oversized')} /> : null}
      <p className="mt-3 text-xs text-gray-500 dark:text-gray-400">{t('skills.appliesNext')}</p>
    </SkillDialog>
  );
}
