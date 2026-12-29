import { listTime } from '@/components/features/admin/list/listTime';
import { useLocale } from '@/components/providers/LocaleProvider';
import { dateTime, Time } from '../shared';

/** A time in a list, short; its zone and UTC are on hover. */
export function ListedTime({ value }: { value: string | null | undefined }) {
  const { locale } = useLocale();
  return (
    <Time value={value} locale={locale}>
      {locale === 'en' ? listTime(value) : dateTime(value, { locale, form: 'minute' })}
    </Time>
  );
}
