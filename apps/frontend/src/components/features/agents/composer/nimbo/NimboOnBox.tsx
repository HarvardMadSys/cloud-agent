'use client';

import type { ComponentProps } from 'react';
import { useModelNotice } from '../SubscriptionMode';
import { Nimbo } from './Nimbo';

type ModelNotice = Parameters<typeof useModelNotice>;

/** Nimbo's seat on the task box, left empty while a notice stands right over the box. */
export function NimboOnBox({
  locked,
  noRepositories,
  config,
  modes,
  ...nimbo
}: ComponentProps<typeof Nimbo> & {
  locked: boolean;
  noRepositories: boolean;
  config: ModelNotice[0];
  modes: ModelNotice[1];
}) {
  const modelNotice = useModelNotice(config, modes);
  return locked || noRepositories || modelNotice ? null : <Nimbo {...nimbo} />;
}
