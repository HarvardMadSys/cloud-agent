import { useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_LABELS, LOCALES } from '@/lib/i18n/locales';

/**
 * A choice of language that changes the page around it in place, as the
 * account menu's does: one button per language, named in that language.
 */
export function LanguageMenu() {
  const { setLocale } = useLocale();
  return (
    <>
      {LOCALES.map((locale) => (
        <button key={locale} type="button" onClick={() => setLocale(locale)}>
          {LOCALE_LABELS[locale]}
        </button>
      ))}
    </>
  );
}
