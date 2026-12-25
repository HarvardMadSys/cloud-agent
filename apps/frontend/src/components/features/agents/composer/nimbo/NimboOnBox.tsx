'use client';

import { useRef, useState, type RefObject } from 'react';
import dynamic from 'next/dynamic';
import { useModelNotice } from '../SubscriptionMode';
import { Nimbo } from './Nimbo';
import { useLocalWeather } from './useLocalWeather';
import { canLocate } from './weatherPlace';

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
  const { choice, weather, reading, lookAgain } = useLocalWeather(account, available);
  const nimbo = useRef<HTMLButtonElement>(null);
  const [talks, setTalks] = useState(false);
  if (hidden) return null;
  // Nothing to offer to a reader who said no, or whose browser cannot tell the place.
  const speaks = available && choice !== 'off' && (choice !== null || canLocate());
  return (
    <>
      <Nimbo
        ref={nimbo}
        taskBox={taskBox}
        cheering={cheering}
        weather={weather ?? undefined}
        talks={speaks ? talks : undefined}
        onPlay={(how) => {
          setTalks(how === 'poke' && speaks);
          if (how === 'poke') lookAgain();
        }}
      />
      {talks ? (
        <WeatherBubble
          weather={weather}
          reading={reading}
          account={account}
          nimbo={nimbo}
          taskBox={taskBox}
          onClose={() => setTalks(false)}
        />
      ) : null}
    </>
  );
}
