export const modelSourcesEn = {
  'modelSource.setupTitle': 'Connect your model to start a task',
  'modelSource.setupDescription':
    'Add the Base URL, API key and model ID from FreeInference or another provider.',
  'modelSource.setupDescriptionFirst': 'You need an API key from a model provider.',
  'modelSource.setupDescriptionProvided':
    '{name}, which this deployment provides, has no model this account can use right now.',
  'modelSource.setupAction': 'Set up a model connection',
  'modelSource.connectionOffTitle': 'Enable a model connection to start a task',
  'modelSource.connectionOffDescription':
    'You have a connection that can run a model, but it is disabled.',
  'modelSource.connectionOffAction': 'Open model connections',
  'gettingStarted.enableModel': 'Enable your model connection',
  'modelSource.disabledTitle': 'Model connections are unavailable',
  'modelSource.disabledDescription':
    'Ask the operator of this deployment to enable personal model connections.',
  'modelSource.groupIncluded': 'Included · {name}',
  'modelSource.groupOwn': 'Your connection · {name}',
  'modelSource.recommended': 'Recommended',
  'modelSource.context': '{size} context',
  'modelSource.price': '{input} in / {output} out per 1M tokens',
  'modelSource.includedNote':
    'This deployment pays for these models. Context sizes and prices are the provider’s listed values.',
  'modelSource.personal': '{model} · {name}',
  'modelSource.personalUnknown': '{model} · personal connection',
  'modelSource.providedUnknown': '{model} · provided by this deployment',
  'modelSource.unavailable': '{label} (unavailable)',
  'modelSource.unavailableHint':
    '{label} cannot run with {runtime}, or its connection no longer offers it. Choose a model to continue.',
  'modelSource.inheritedUnavailable':
    'This task runs on {label}, which is unavailable. Choose a model for this run.',
  'modelSource.usageProvided': 'Ran on a model this deployment provides.',
  'modelSource.steerQueued':
    'A different model is selected, so this message starts the next run instead of joining the run in progress.',
  'modelSource.sendNowMismatch':
    'This message uses a different model or source than the run in progress, so it starts its own next run.',
} as const;
