'use client';

import { createContext, useContext } from 'react';

import { unshared, useSharedValue, type Shared } from '@/lib/sharedValue';

/** Which step of its turn a message arrived during, by the `spanId` of the message's row. */
export type StepOfSteer = (spanId: string) => number | null;

export const SteerSteps = createContext<Shared<StepOfSteer>>(unshared(() => null));

/**
 * The step a message sent into a running turn arrived during. Null when the agent had taken no step
 * before it, or outside a conversation page. Its reader draws again only for another number.
 */
export function useSteerStep(spanId: string | undefined): number | null {
  return useSharedValue(useContext(SteerSteps), (stepOf) =>
    spanId === undefined ? null : stepOf(spanId),
  );
}
