'use client';

import { useRef, useState } from 'react';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { locate, type NoPlace } from './locate';
import { weatherKey } from './useLocalWeather';
import { useWeatherChoice } from './weatherPlace';

/** Turns the weather on, which asks the browser for the place, and off, which forgets it. */
export function useWeatherSwitch(account: string | undefined) {
  const [choice, choose] = useWeatherChoice(account);
  const [asking, setAsking] = useState<'reader' | 'browser' | null>(null);
  const [problem, setProblem] = useState<NoPlace | null>(null);
  /** The latest ask of this view; turning the weather off ends it. */
  const asked = useRef<AbortController>();

  async function turnOn() {
    if (asking) return;
    const turn = (asked.current = new AbortController());
    setAsking('reader');
    try {
      const place = await locate(() => setAsking('browser'), turn.signal);
      // A yes counts even if its view has closed since, but not over a no said since anywhere.
      choose((current) => (current === choice ? place : current));
      setProblem(null);
    } catch (why) {
      if (turn.signal.aborted) return;
      setProblem(why as NoPlace);
    }
    setAsking(null);
  }

  function turnOff() {
    asked.current?.abort();
    setAsking(null);
    setProblem(null);
    choose(() => 'off');
    appQueryClient.removeQueries({ queryKey: weatherKey(account) });
  }

  return { on: choice !== null && choice !== 'off', asking, problem, turnOn, turnOff };
}
