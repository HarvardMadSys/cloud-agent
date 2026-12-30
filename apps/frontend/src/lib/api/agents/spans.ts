// What the server says of a turn's trajectory.

import type { ApiSchemas } from '../generated';
import type { Sent } from '../sent';

type SpanView = ApiSchemas['SpanView'];
type ToldSpanView = ApiSchemas['ToldSpanView'];

/** The server leaves out a fact that is not known, so `facts` is not `Sent`. */
export type Span = Readonly<Omit<Sent<SpanView>, 'facts'> & Pick<SpanView, 'facts'>>;

/** A span with what went into it, what came out of it, and what else was said of it. */
export type ToldSpan = Span & Readonly<Required<Pick<ToldSpanView, 'input' | 'output' | 'data'>>>;

/** One line of an attempt's log. A field that says nothing is absent. */
export type TrajectoryRecord = ApiSchemas['AgentAttemptRecords']['records'][number];

/** An attempt, and its spans as its log up to `seq` adds up to them, in the order they opened. */
export type AttemptLog = Readonly<
  Omit<Sent<ApiSchemas['AgentAttemptLog']>, 'spans'> & { spans: readonly ToldSpan[] }
>;

/** When an attempt ran, how it stands, and how long its tool calls took together. */
export type AttemptHead = Omit<AttemptLog, 'job_id' | 'turn_no' | 'seq' | 'spans'>;

/** Each turn's attempts, by the turn's job id, the oldest first. */
export type Trajectory = ReadonlyMap<string, readonly AttemptLog[]>;
