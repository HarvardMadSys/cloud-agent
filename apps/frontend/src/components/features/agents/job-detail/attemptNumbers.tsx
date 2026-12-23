'use client';

// The number each attempt has within its turn, from the attempts' timing: the rows a conversation
// lists its turns by do not name their attempts.

import { createContext, useContext, useState, type ReactNode } from 'react';

import type { AttemptTiming } from '../trajectory/attemptTimings';

/** Each turn's attempts by its job id: an attempt's number by the attempt's id. */
export type AttemptNumbers = ReadonlyMap<string, ReadonlyMap<number, number>>;

const NumbersContext = createContext<AttemptNumbers>(new Map());

/**
 * `known` with the numbers `attempts` say. An attempt keeps its number while its turn's timing is
 * read again. `known` itself when nothing changed.
 */
export function readAttemptNumbers(
  known: AttemptNumbers,
  attempts: readonly AttemptTiming[],
): AttemptNumbers {
  let next: Map<string, ReadonlyMap<number, number>> | null = null;
  for (const { key, attemptNo } of attempts) {
    if (attemptNo === null) continue;
    const end = key.lastIndexOf(':');
    const jobId = key.slice(0, end);
    const attemptId = Number(key.slice(end + 1));
    const numbers = (next ?? known).get(jobId);
    if (numbers?.get(attemptId) === attemptNo) continue;
    next ??= new Map(known);
    next.set(jobId, new Map(numbers).set(attemptId, attemptNo));
  }
  return next ?? known;
}

export function AttemptNumbersProvider({
  attempts,
  children,
}: {
  attempts: readonly AttemptTiming[];
  children: ReactNode;
}) {
  const [known, setKnown] = useState<AttemptNumbers>(() => new Map());
  const numbers = readAttemptNumbers(known, attempts);
  if (numbers !== known) setKnown(numbers);
  return <NumbersContext.Provider value={numbers}>{children}</NumbersContext.Provider>;
}

/** Empty outside a conversation page. */
export function useAttemptNumbers(): AttemptNumbers {
  return useContext(NumbersContext);
}
