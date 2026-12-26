'use client';

import { useRef, useState, type RefObject } from 'react';
import dynamic from 'next/dynamic';
import { useModelNotice } from '../SubscriptionMode';
import { Nimbo } from './Nimbo';
import { useLocalWeather } from './useLocalWeather';

type ModelNotice = Parameters<typeof useModelNotice>;

const WeatherBubble = dynamic(() => import('./WeatherBubble'), { ssr: false });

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
        onPlay={(how) => {
          setTalks(how === 'poke' && weather !== null);
          if (how === 'poke') lookAgain();
        }}
      />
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
