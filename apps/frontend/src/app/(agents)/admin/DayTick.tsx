import { utcDayName } from '@/components/features/admin/dates';

const startsMonth = (day: { date: string } | undefined) => day?.date.endsWith('-01') ?? false;

/**
 * `22 Dec`, under the bar of a day among a week's. In a narrow chart, whose days would touch, only
 * the first day and the first of a month say the month, and never two side by side. The chart is a
 * container for it.
 */
export function DayTick({ days, index }: { days: { date: string }[]; index: number }) {
  const [day, month] = utcDayName(days[index].date, { year: 'never' }).split(' ');
  const always = startsMonth(days[index]) || (index === 0 && !startsMonth(days[1]));
  return (
    <>
      {day}
      <span className={always ? '' : 'hidden [@container(min-width:26rem)]:inline'}> {month}</span>
    </>
  );
}
