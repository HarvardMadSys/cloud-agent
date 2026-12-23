import type {
  AgentAttemptTelemetryApi,
  AttemptResourcesApi,
  ProcessObservationApi,
  ToolCallResourcesApi,
} from '@/lib/api/agents';
import type { ProcessObservation, ToolCallResources, TurnResources } from '../types';

/** A call's numbers once its list was truncated: a dropped call may own any of them. */
const UNATTRIBUTABLE = {
  sampleCount: 0,
  cpuUsec: null,
  memPeakBytes: null,
  exclusive: false,
  processCpuUsec: null,
  processMemPeakBytes: null,
  processResourcesPartial: false,
};

/** Rename the host's rollup into the UI's shape, keeping every null a null. */
export function toTurnResources(api: AttemptResourcesApi): TurnResources {
  const toolCallsTruncated = api.tool_calls_truncated === true;
  const processObserver = api.process_observer ?? null;
  const processObservationComplete =
    processObserver !== null &&
    api.process_observation_complete === true &&
    !api.process_events_lost &&
    !api.processes_truncated;
  const toolCalls = (api.tool_calls ?? []).map((row) => {
    const call = toToolCallResources(row);
    if (toolCallsTruncated) Object.assign(call, UNATTRIBUTABLE);
    // An incomplete census may have lost a process the call started, so its
    // exit-accounted numbers are floors.
    if (!processObservationComplete && call.processCount > 0) call.processResourcesPartial = true;
    return call;
  });
  return {
    cpuUsec: api.cpu_usec,
    memPeakBytes: api.mem_peak_bytes,
    netRxBytes: api.net_rx_bytes,
    netTxBytes: api.net_tx_bytes,
    coverage: api.coverage,
    toolTimeMs: toolCallsTruncated ? null : (api.tool_time_ms ?? null),
    toolCalls,
    toolCallsTruncated,
    processObserver,
    processObservationComplete,
    processes: (api.processes ?? []).map(toProcessObservation),
  };
}

/** One number per counter; `exclusive` says whether it is this call's alone. */
function toToolCallResources(api: ToolCallResourcesApi): ToolCallResources {
  const exclusive = api.cpu_usec_exclusive !== null || api.mem_peak_exclusive_bytes !== null;
  return {
    toolUseId: api.tool_use_id,
    timingSource: api.timing_source === 'exact' ? 'exact' : 'message',
    durationMs: api.duration_ms,
    sampleCount: api.sample_count,
    cpuUsec: exclusive ? api.cpu_usec_exclusive : api.cpu_usec_shared,
    memPeakBytes: exclusive ? api.mem_peak_exclusive_bytes : api.mem_peak_shared_bytes,
    exclusive,
    processCount: api.process_count ?? 0,
    processCpuUsec: api.process_cpu_usec ?? null,
    processMemPeakBytes: api.process_mem_peak_bytes ?? null,
    processResourcesPartial: api.process_resources_partial === true,
  };
}

function toProcessObservation(api: ProcessObservationApi): ProcessObservation {
  return {
    processSeq: api.process_seq,
    pid: api.pid,
    comm: api.comm,
    executable: api.executable,
    startedOffsetMs: api.started_offset_ms,
    durationMs: api.duration_ms,
    exitCode: api.exit_code,
    toolCallSeqs: api.tool_call_seqs,
    cpuUsec: api.cpu_usec ?? null,
    memPeakBytes: api.mem_peak_bytes ?? null,
    ioReadBytes: api.io_read_bytes ?? null,
    ioWriteBytes: api.io_write_bytes ?? null,
  };
}

/** One attempt's time and what was measured of it, each absent when the host did not say. */
export function toAttemptTelemetry(api: AgentAttemptTelemetryApi): {
  durationMs?: number;
  resources?: TurnResources;
} {
  return {
    ...(typeof api.duration_ms === 'number' ? { durationMs: api.duration_ms } : {}),
    ...(api.resources ? { resources: toTurnResources(api.resources) } : {}),
  };
}
