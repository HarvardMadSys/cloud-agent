'use client';

import { useEffect, useRef, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import type { TranslationKey } from '@/lib/i18n/translate';
import '@/lib/i18n/dictionaries/nimbo';
import type { NimboWeather } from './NimboWeather';
import { useWeatherSwitch } from './useWeatherSwitch';
import { ASKING, PROBLEM } from './weatherWords';
import { WeatherSource } from './WeatherSource';

const HEAVY: Partial<Record<NimboWeather['sky'], TranslationKey>> = {
  drizzle: 'nimbo.sky.heavyDrizzle',
  rain: 'nimbo.sky.heavyRain',
  snow: 'nimbo.sky.heavySnow',
  thunder: 'nimbo.sky.heavyThunder',
};

/** What Nimbo sees outside, in words. */
function Report({ weather, reading }: { weather: NimboWeather | null; reading: boolean }) {
  const t = useT();
  if (!weather) return <p>{t(reading ? 'nimbo.weather.reading' : 'nimbo.weather.none')}</p>;
  const { sky, heavy, temperatureC } = weather;
  return (
    <>
      <p className="text-sm font-medium">
        {t('nimbo.weather.now', {
          sky: t((heavy && HEAVY[sky]) || `nimbo.sky.${sky}`),
          celsius: Math.round(temperatureC),
          fahrenheit: Math.round(temperatureC * 1.8 + 32),
        })}
      </p>
      <WeatherSource />
    </>
  );
}

/**
 * What Nimbo says when it is poked: it offers the weather to a reader who has not said yes or no,
 * and tells it to one who said yes. It takes no focus, so the caret stays where the reader writes.
 */
export default function WeatherBubble({
  account,
  weather,
  reading,
  nimbo,
  taskBox,
  onClose,
}: {
  account?: string;
  weather: NimboWeather | null;
  reading: boolean;
  /** What it stands beside, whose presses are play. */
  nimbo: RefObject<HTMLElement | null>;
  taskBox: RefObject<HTMLElement | null>;
  onClose: () => void;
}) {
  const t = useT();
  const bubble = useRef<HTMLDivElement>(null);
  const { on, asking, problem, turnOn, turnOff } = useWeatherSwitch(account);
  /** Where Escape leaves the reader: where they were. */
  const before = useRef<HTMLElement | null>(null);
  useEffect(() => {
    before.current = document.activeElement as HTMLElement | null;
  }, []);
  useDismissOutside(true, [bubble, nimbo], onClose, { focus: false });
  useTopLayerEscape(true, onClose, before);
  // The buttons go with the question. A reader who had one of them focused stays here.
  const answered = useRef(false);
  useEffect(() => {
    if (on && answered.current) bubble.current?.focus({ preventScroll: true });
  }, [on]);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const box = taskBox.current;
    const typed = () => close.current();
    box?.addEventListener('input', typed);
    return () => box?.removeEventListener('input', typed);
  }, [taskBox]);

  return (
    <div
      ref={bubble}
      role="group"
      tabIndex={-1}
      aria-label="Nimbo"
      // The (i) note opens in here, so that a press in it is not one elsewhere.
      data-popover-host
      className="ui-nimbo-bubble"
    >
      {/* One live region from the question to its answer, so that the answer is read out. */}
      <div role="status">
        {on ? (
          <Report weather={weather} reading={reading} />
        ) : (
          <>
            <p className="text-sm font-medium">{t('nimbo.weather.invite')}</p>
            <p>
              {t(asking ? ASKING[asking] : problem ? PROBLEM[problem] : 'nimbo.weather.uses')}{' '}
              <About name={t('nimbo.weather.setting')}>
                <p>{t('nimbo.weather.about')}</p>
                <WeatherSource />
              </About>
            </p>
          </>
        )}
      </div>
      {on ? null : (
        <div className="mt-2 flex flex-wrap gap-2">
          <button
            type="button"
            className="ui-button ui-button-primary ui-button-compact ui-button-held"
            aria-disabled={asking !== null}
            aria-busy={asking !== null}
            onClick={() => {
              answered.current = true;
              void turnOn();
            }}
          >
            {t(problem ? 'nimbo.weather.again' : 'nimbo.weather.show')}
          </button>
          <button
            type="button"
            className="ui-button ui-button-secondary ui-button-compact"
            onClick={() => {
              turnOff();
              onClose();
              nimbo.current?.focus({ preventScroll: true });
            }}
          >
            {t('nimbo.weather.decline')}
          </button>
        </div>
      )}
    </div>
  );
}
