// What each number about a conversation's time and tokens counts, as the hover
// text it carries wherever it appears: the Trajectory, the chat, Context and
// Usage. One definition per number. Where two views measure differently on
// purpose they have different names, and each text names the other one: the
// Trajectory times runs and tool calls as the sandbox recorded them, Context
// from the stored events.

export const metricsEn = {
  'metric.recordedExecution':
    'From each run’s start to its end, summed over the runs. The line under the composer counts the same. Context’s active time is shorter: it starts at each run’s first recorded event and stops at its last.',
  'metric.usingTools':
    'Time the sandbox measured tool calls running; overlapping calls count once. Context’s Tool runs times the same calls from when the platform received each call and its result, so the two can differ by a few seconds.',
  'metric.otherWork':
    'Recorded execution minus the time using tools: model requests, thinking and the harness’s own work.',
  'metric.activeTime':
    'From each execution’s first recorded event to its last, summed. The Trajectory’s Recorded execution also counts each run’s start-up and wrap-up, so it is longer.',
  'metric.toolRuns':
    'From a call to its result as the platform received them, outside model requests; parallel calls count once. The Trajectory’s Using tools times the same calls in the sandbox, so the two can differ by a few seconds.',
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
