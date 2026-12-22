import { useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_LABELS, LOCALES } from '@/lib/i18n/locales';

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
