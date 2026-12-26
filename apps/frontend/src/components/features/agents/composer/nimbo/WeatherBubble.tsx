'use client';

import { useEffect, useRef, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { announce } from '@/lib/announce';
import type { TranslationKey } from '@/lib/i18n/translate';
import '@/lib/i18n/dictionaries/nimbo';
import type { NimboWeather } from './NimboWeather';
import { useSpeaksInPlace } from './useSpeaksInPlace';
import { WeatherSource } from './WeatherSource';

const HEAVY: Partial<Record<NimboWeather['sky'], TranslationKey>> = {
  drizzle: 'nimbo.sky.heavyDrizzle',
  rain: 'nimbo.sky.heavyRain',
  snow: 'nimbo.sky.heavySnow',
  thunder: 'nimbo.sky.heavyThunder',
};

/**
 * What Nimbo says when it is poked: the weather it wears. It takes no focus, so the caret stays
 * where the reader writes.
 */
export default function WeatherBubble({
  weather,
  nimbo,
  taskBox,
  onClose,
}: {
  weather: NimboWeather;
  /** What it stands beside, whose presses are play. */
  nimbo: RefObject<HTMLElement | null>;
  taskBox: RefObject<HTMLElement | null>;
  onClose: () => void;
}) {
  const t = useT();
  const bubble = useRef<HTMLDivElement>(null);
  useSpeaksInPlace(bubble);
  /** Where Escape leaves the reader: where they were. */
  const before = useRef<HTMLElement | null>(null);
  useEffect(() => {
    before.current = document.activeElement as HTMLElement | null;
  }, []);
  useDismissOutside(true, [bubble, nimbo], onClose, { focus: false });
  useTopLayerEscape(true, onClose, before);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const box = taskBox.current;
    const typed = () => close.current();
    box?.addEventListener('input', typed);
    return () => box?.removeEventListener('input', typed);
  }, [taskBox]);

  const { sky, heavy, temperatureC } = weather;
  const now = t('nimbo.weather.now', {
    sky: t((heavy && HEAVY[sky]) || `nimbo.sky.${sky}`),
    celsius: Math.round(temperatureC),
    fahrenheit: Math.round(temperatureC * 1.8 + 32),
  });
  useEffect(() => announce(now), [now]);
  return (
    <div
      ref={bubble}
      role="group"
      aria-label="Nimbo"
      // The (i) note opens in here, so that a press in it is not one elsewhere.
      data-popover-host
      className="ui-nimbo-bubble"
    >
      <p className="text-sm font-medium">{now}</p>
      <WeatherSource />{' '}
      <About name={t('nimbo.weather.setting')}>
        <p>{t('nimbo.weather.about')}</p>
        <p>{t('nimbo.weather.turnOff')}</p>
      </About>
    </div>
  );
}
