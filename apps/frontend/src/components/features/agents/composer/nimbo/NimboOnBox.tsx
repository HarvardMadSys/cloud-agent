'use client';

import { useRef, useState, type RefObject } from 'react';
import { useModelNotice } from '../SubscriptionMode';
import { aside } from './aside';
import { Nimbo, type NimboLook } from './Nimbo';
import type { NimboRoom } from './sources';
import { useLocalWeather } from './useLocalWeather';

type ModelNotice = Parameters<typeof useModelNotice>;

const WeatherBubble = aside(() => import('./WeatherBubble').then((part) => part.default));
// Its reactions are asked for once the page is drawn, and are no part of its first load.
const NimboMind = aside(() => import('./NimboMind').then((part) => part.default));

/** Nimbo's seat on the task box, left empty while a notice stands right over the box. */
export function NimboOnBox({
  account,
  locked,
  noRepositories,
  config,
  modes,
  taskBox,
  cheering,
  reasoning,
  hushed = false,
}: Pick<NimboRoom, 'reasoning'> & {
  account?: string;
  locked: boolean;
  noRepositories: boolean;
  config: ModelNotice[0];
  modes: ModelNotice[1];
  taskBox: RefObject<HTMLTextAreaElement>;
  /** A task is being started. */
  cheering: boolean;
  /** It says only what informs: a newcomer reads the title first, which its bubble lies over. */
  hushed?: boolean;
}) {
  const modelNotice = useModelNotice(config, modes);
  const hidden = locked || noRepositories || Boolean(modelNotice);
  const available = !hidden && account !== undefined && config?.weather_enabled === true;
  const { weather, lookAgain } = useLocalWeather(account, available);
  const nimbo = useRef<HTMLButtonElement>(null);
  const [talks, setTalks] = useState(false);
  const [look, setLook] = useState<NimboLook>({});
  const [played, setPlayed] = useState(0);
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
      <NimboMind
        account={account}
        taskBox={taskBox}
        reasoning={reasoning}
        starting={cheering}
        quiet={talks && weather !== null}
        hushed={hushed}
        played={played}
        onLook={setLook}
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
