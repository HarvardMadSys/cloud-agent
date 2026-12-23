'use client';

import { createContext, useContext, useMemo, useState, type ReactNode } from 'react';

import type { GoalReport } from '../types';

interface LoadedReport {
  report?: GoalReport;
  give: (report: GoalReport) => void;
}

const LoadedReportContext = createContext<LoadedReport>({ give: () => undefined });

/**
 * One turn, whose long reply may be read in parts: the report is at its end, and the note that a
 * goal round opens with shows it once that part is loaded.
 */
export function LoadedReportRoom({
  turnKey,
  children,
}: {
  turnKey: string | undefined;
  children: ReactNode;
}) {
  // The place stays when the next turn takes it, and the report does not.
  const [held, setHeld] = useState<{ turnKey?: string; report: GoalReport }>();
  const report = held?.turnKey === turnKey ? held?.report : undefined;
  const value = useMemo(
    () => ({ report, give: (next: GoalReport) => setHeld({ turnKey, report: next }) }),
    [report, turnKey],
  );
  return <LoadedReportContext.Provider value={value}>{children}</LoadedReportContext.Provider>;
}

export const useLoadedReport = () => useContext(LoadedReportContext);
