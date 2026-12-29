// One definition per number. The Trajectory times runs and tool calls as the sandbox recorded them,
// Context from the stored events, so the two have different names.

export const metricsEn = {
  'metric.recordedExecution':
    'From each run’s start to its end, summed over the runs. The Trajectory, Context and the status line on the composer all show this number.',
  'metric.usingTools':
    'Time tool calls ran, as the sandbox measured them, or else from each call to its result. Overlapping calls count once. Context’s Tool runs times the same calls from when the platform received each call and its result, so the two can differ by a few seconds.',
  'metric.otherWork':
    'Elapsed minus the time using tools: model requests, thinking and the harness’s own work.',
  'metric.toolRuns':
    'From a call to its result as the platform received them, outside model requests; parallel calls count once. The Trajectory’s Using tools has the sandbox’s own times of the same calls, so the two can differ by a few seconds.',
  'metric.inputTokens':
    'Everything the model read, as the agent reported it, cache reads and cache writes included. Every screen counts input tokens this way.',
  'metric.inputTokensCount': '{count} input tokens, cache reads and cache writes included.',
  'metric.inputRaw':
    'This agent’s counters do not say whether its input includes cache reads, so this is the count it reported, under its own name.',
  'metric.uncachedInput':
    'The part of the input neither read from nor written to the cache. Input tokens elsewhere include both.',
  'metric.cacheRead':
    'Input the provider served from its prompt cache. It is part of the input tokens, not added to them.',
  'metric.cacheUnknown':
    'As the agent reported it. Its counters do not say whether its input count includes this.',
  'metric.cacheWrite':
    'Input the provider stored in its prompt cache for later requests. It is part of the input tokens, not added to them.',
};
