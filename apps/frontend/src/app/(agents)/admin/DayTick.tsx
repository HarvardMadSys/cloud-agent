import { utcDayName } from '@/components/features/admin/dates';

/**
 * `22 Dec`, under the bar of a day among a week's. In a narrow chart, whose days would touch, the
 * month is said where it starts. The chart is a container for it.
 */
export function DayTick({ date, first }: { date: string; first: boolean }) {
  const [day, month] = utcDayName(date, { year: 'never' }).split(' ');
  const starts = first || day === '1';
  return (
    <>
      {day}
      <span className={starts ? '' : 'hidden [@container(min-width:26rem)]:inline'}> {month}</span>
    </>
  );
}
