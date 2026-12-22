// The task header's context meter (`job-detail/ContextMeter.tsx`) and the
// composers' line of what a message carries (`composer/ContextBar.tsx`).
//
// The meter's number is one finished request's input as the agent reported it.
// The words never call it the live window.

export const contextMeterEn = {
  'contextMeter.size': 'Latest request: {tokens} tokens',
  'contextMeter.ofWindow': 'Latest request: {tokens} of a {window} token window, {share}',
  'contextMeter.withLevel': '{size}. {level}',
  'contextMeter.high': 'High',
  'contextMeter.nearlyFull': 'Nearly full',
  'contextMeter.hint':
    'Input of the main agent’s latest finished request, as reported, not what the window holds now. Opens Context.',
  'contextMeter.earlierWindow': 'The window was reported by an earlier run on the same model.',
  'contextMeter.compacted': 'The agent has compacted the conversation since.',
  'contextMeter.mayCompact': 'The agent may compact the conversation close to the limit.',

  'contextBar.label': 'Selected for this message',
  'contextBar.environment': 'Environment',
  'contextBar.goalTitle': 'The message is sent as the task’s goal.',
  'contextBar.toolSchemas': 'Tool schemas',
  'contextBar.toolSchemasTitle':
    'Estimated size of the schemas the latest request’s run sent, tools: {count}. Opens Context.',
};
