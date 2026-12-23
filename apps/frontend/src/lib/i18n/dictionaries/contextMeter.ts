// The meter's number is one finished request's input as the agent reported it, never the live
// window.

export const contextMeterEn = {
  'contextMeter.size': 'Latest request: {tokens} tokens',
  'contextMeter.ofWindow': 'Latest request: {tokens} of a {window} token window, {share}',
  'contextMeter.notReported': 'Not reported',
  'contextMeter.noSize': 'Latest request: size not reported',
  'contextMeter.noSizeOfWindow': 'Latest request: size not reported, in a {window} token window',
  'contextMeter.withLevel': '{size}. {level}',
  'contextMeter.high': 'High',
  'contextMeter.nearlyFull': 'Nearly full',
  'contextMeter.hint':
    'Input of the main agent’s latest finished request, as reported, not what the window holds now. Opens Context.',
  'contextMeter.noSizeHint':
    'The model’s endpoint did not report how large the input of the main agent’s latest finished request was. Opens Context.',
  'contextMeter.earlierWindow': 'The window was reported by an earlier run on the same model.',
  'contextMeter.compacted': 'The agent has compacted the conversation since.',
  'contextMeter.mayCompact': 'The agent may compact the conversation close to the limit.',

  'contextBar.label': 'Selected for this message',
  'contextBar.environment': 'Environment',
  'contextBar.goalTitle': 'The message is sent as the task’s goal.',
  'contextBar.toolSchemas': 'Tool schemas',
  'contextBar.toolSchemasTitle':
    'Estimated size of the schemas the latest request’s run sent, tools: {count}. Opens Context.',
  'context.loading': 'Loading context…',
  'context.loadError': 'Could not load this task’s context.',
  'context.about': 'About {card}',
  // The mark and space are the language's.
  'context.noteTerm': '{term}. ',
};
