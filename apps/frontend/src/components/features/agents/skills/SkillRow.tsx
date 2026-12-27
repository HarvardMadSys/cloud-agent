'use client';

import { useLocale } from '@/components/providers';
import { Switch } from '@/components/ui/Switch';
import type { SkillSummaryApi } from '@/lib/api/skills';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { RowMenu } from '@/components/ui/RowMenu';
import { SettingsRow } from '@/components/features/settings/layout';
import '@/lib/i18n/dictionaries/skillLibrary';

export const SOURCE_LABELS = {
  created: 'skillLibrary.source.created',
  uploaded: 'skillLibrary.source.uploaded',
  github: 'skillLibrary.source.github',
} as const satisfies Record<SkillSummaryApi['source'], TranslationKey>;
export type SkillAction = 'view' | 'edit' | 'remove';

function addedLabel(t: Translator, iso: string): string | null {
  const date = new Date(iso);
  if (!Number.isFinite(date.getTime())) return null;
  const today = new Date();
  const day = (value: Date) => Date.UTC(value.getFullYear(), value.getMonth(), value.getDate());
  const days = Math.max(0, Math.round((day(today) - day(date)) / 86_400_000));
  if (days === 0) return t('skillLibrary.addedToday');
  return days === 1
    ? t('skillLibrary.addedYesterday')
    : t('skillLibrary.addedDaysAgo', { count: days });
}

export function SkillRow({
  skill,
  busy,
  onToggle,
  onAction,
}: {
  skill: SkillSummaryApi;
  /** A skill's default is being saved; the switch ignores a press meanwhile. */
  busy: boolean;
  onToggle: () => void;
  onAction: (action: SkillAction) => void;
}) {
  const { t, locale } = useLocale();
  const added = addedLabel(t, skill.created_at);
  const actions: { action: SkillAction; label: string }[] = [
    { action: 'view', label: t('skillLibrary.viewDetails') },
    ...(skill.source === 'github'
      ? []
      : [{ action: 'edit' as const, label: t('skillLibrary.edit') }]),
    { action: 'remove', label: t('skillLibrary.remove') },
  ];

  return (
    <SettingsRow
      as="li"
      mono
      title={
        <button
          type="button"
          onClick={() => onAction('view')}
          aria-label={t('skillLibrary.view', { name: skill.name })}
          className="ui-focus-ring rounded-sm text-left hover:underline"
        >
          {skill.name}
        </button>
      }
      description={
        <>
          <span className="block truncate">
            {t(SOURCE_LABELS[skill.source])} · {skill.description}
          </span>
          {added ? (
            <time
              dateTime={skill.created_at}
              title={new Date(skill.created_at).toLocaleString(LOCALE_HTML_LANG[locale])}
              className="block"
            >
              {added}
            </time>
          ) : null}
        </>
      }
    >
      <span
        aria-hidden="true"
        title={t('skillLibrary.autoUseHint')}
        className="text-[13px] leading-5 text-secondary"
      >
        {t('skillLibrary.autoUse')}
      </span>
      <Switch
        aria-label={t('skillLibrary.autoUseOf', { name: skill.name })}
        checked={skill.default_enabled}
        onChange={onToggle}
        busy={busy}
      />
      <RowMenu
        label={t('skillLibrary.manage', { name: skill.name })}
        items={actions.map(({ action, label }) => ({
          label,
          destructive: action === 'remove',
          onSelect: () => onAction(action),
        }))}
      />
    </SettingsRow>
  );
}
