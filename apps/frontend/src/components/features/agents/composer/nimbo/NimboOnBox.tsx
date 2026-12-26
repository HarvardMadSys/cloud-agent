'use client';

import { useEffect, useRef, useState, type RefObject } from 'react';
import { useModelNotice } from '../SubscriptionMode';
import { aside } from './aside';
import { Nimbo, type NimboLook } from './Nimbo';
import { useLocalWeather } from './useLocalWeather';

type ModelNotice = Parameters<typeof useModelNotice>;

const WeatherBubble = aside(() => import('./WeatherBubble').then((part) => part.default));
const NimboMind = aside(() => import('./NimboMind').then((part) => part.default));

/** Its reactions are asked for this long after the page, which has more urgent things to load. */
const MINDS_AFTER_MS = 800;

function useAfter(ms: number): boolean {
  const [passed, setPassed] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setPassed(true), ms);
    return () => window.clearTimeout(timer);
  }, [ms]);
  return passed;
}

/** Nimbo's seat on the task box, left empty while a notice stands right over the box. */
export function NimboOnBox({
  account,
  locked,
  noRepositories,
  config,
  modes,
  taskBox,
  cheering,
}: {
  account?: string;
  locked: boolean;
  noRepositories: boolean;
  config: ModelNotice[0];
  modes: ModelNotice[1];
  taskBox: RefObject<HTMLTextAreaElement>;
  /** A task is being started. */
  cheering: boolean;
}) {
  const modelNotice = useModelNotice(config, modes);
  const hidden = locked || noRepositories || Boolean(modelNotice);
  const available = !hidden && account !== undefined && config?.weather_enabled === true;
  const { weather, lookAgain } = useLocalWeather(account, available);
  const nimbo = useRef<HTMLButtonElement>(null);
  const [talks, setTalks] = useState(false);
  const announcer = useRef<HTMLSpanElement>(null);
  const [look, setLook] = useState<NimboLook>({});
  const [played, setPlayed] = useState(0);
  const minds = useAfter(MINDS_AFTER_MS);
  // Once the weather has gone, it does not speak up by itself when the weather is back.
  if (talks && !weather) setTalks(false);
  if (hidden) return null;
  return (
    <>
      <Nimbo
        ref={nimbo}
        taskBox={taskBox}
        cheering={cheering}
        weather={weather ?? undefined}
        talks={weather ? talks : undefined}
        {...look}
        onPlay={(how) => {
          setPlayed((count) => count + 1);
          setTalks(how === 'poke' && weather !== null);
          if (how === 'poke') lookAgain();
        }}
      />
      {/* Here from the start, so that a line put in it later is read out. */}
      <span ref={announcer} aria-live="polite" className="sr-only" />
      {minds ? (
        <NimboMind
          account={account}
          taskBox={taskBox}
          quiet={talks && weather !== null}
          played={played}
          announcer={announcer}
          onLook={setLook}
        />
      ) : null}
      {talks && weather ? (
        <WeatherBubble
          weather={weather}
          nimbo={nimbo}
          taskBox={taskBox}
          onClose={() => setTalks(false)}
        />
      ) : null}
    </>
  );
}
