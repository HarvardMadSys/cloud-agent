// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { DayTick } from './DayTick';

/** What a narrow chart says under these days, and what a wide one does. */
function said(...dates: string[]) {
  const days = dates.map((date) => ({ date }));
  const { container } = render(
    <>
      {days.map(({ date }, index) => (
        <p key={date}>
          <DayTick days={days} index={index} />
        </p>
      ))}
    </>,
  );
  const wide = [...container.querySelectorAll('p')].map((day) => day.textContent);
  container.querySelectorAll('.hidden').forEach((month) => month.remove());
  return { wide, narrow: [...container.querySelectorAll('p')].map((day) => day.textContent) };
}

describe('DayTick', () => {
  it('says the month with the first day, and where the next one starts', () => {
    expect(said('2026-11-29', '2026-11-30', '2026-12-01', '2026-12-02')).toEqual({
      wide: ['29 Nov', '30 Nov', '1 Dec', '2 Dec'],
      narrow: ['29 Nov', '30', '1 Dec', '2'],
    });
  });

  it('does not say it side by side', () => {
    expect(said('2026-12-31', '2027-01-01', '2027-01-02').narrow).toEqual(['31', '1 Jan', '2']);
    expect(said('2026-12-31').narrow).toEqual(['31 Dec']);
  });
});
