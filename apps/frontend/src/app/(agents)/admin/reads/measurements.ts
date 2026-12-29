import {
  getMeasurement,
  getMeasurementWriterStatus,
  getProfilingControl,
  listMeasurements,
  listProfilingRuns,
  summarizeProfilingRun,
  type MeasurementFilters,
  type ProfilingControlSnapshot,
} from '@/lib/api/adminMeasurements';

import { adminKept } from '../adminKept';

/** The catalogue is a bounded page, not the whole history. */
const PROFILING_RUNS_LISTED = 50;
export const profilingRuns = adminKept('profiling-runs', (signal) =>
  listProfilingRuns({ limit: PROFILING_RUNS_LISTED }, signal),
);
export const profilingSummary = adminKept('profiling-summary', async (signal, runId: string) => ({
  ...(await summarizeProfilingRun(runId, signal)),
  read_at: Date.now(),
}));
export const samples = adminKept('samples', async (signal, filters: MeasurementFilters) => ({
  ...(await listMeasurements(filters, signal)),
  read_at: Date.now(),
}));
export const sampleDetail = adminKept('sample', (signal, id: string) => getMeasurement(id, signal));
export const measurementWriter = adminKept('measurement-writer', (signal) =>
  getMeasurementWriterStatus(signal),
);
/** `readAtMs` is on `performance.now()`, so a clock adjustment cannot move a countdown back. */
export interface ProfilingControlRead {
  control: ProfilingControlSnapshot;
  readAtMs: number;
}
export const profilingControl = adminKept(
  'profiling-control',
  async (signal): Promise<ProfilingControlRead> => {
    const control = await getProfilingControl(signal);
    return { control, readAtMs: performance.now() };
  },
);
