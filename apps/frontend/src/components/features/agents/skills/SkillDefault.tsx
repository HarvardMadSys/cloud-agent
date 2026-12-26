import { useT } from '@/components/providers';
import '@/lib/i18n/dictionaries/skillLibrary';

export function SkillDefault({
  checked,
  onChange,
  disabled = false,
  busy = false,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  disabled?: boolean;
  /** Its own change is being saved: held, so that it keeps focus. */
  busy?: boolean;
}) {
  const t = useT();
  return (
    <label className="mt-5 flex items-start gap-2 text-sm text-gray-700 dark:text-gray-200">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => {
          if (!busy) onChange(event.target.checked);
        }}
        disabled={disabled}
        aria-disabled={busy || undefined}
        className="ui-button-held mt-0.5"
      />
      {t('skillLibrary.useByDefault')}
    </label>
  );
}
