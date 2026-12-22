export const modelSourcesEn = {
  'modelSource.setupTitle': 'Connect your model to start a task',
  'modelSource.setupDescription':
    'Add the Base URL, API key and model ID from FreeInference or another provider. Your provider manages billing and usage limits; this account has no shared model allowance.',
  'modelSource.setupDescriptionProvided':
    '{name}, which this deployment provides, has no model this account can use right now. To start a task, add a connection of your own: the Base URL, API key and model ID from your provider, which manages its billing and usage limits.',
  'modelSource.setupAction': 'Set up a model connection',
  'modelSource.connectionOffTitle': 'Enable a model connection to start a task',
  'modelSource.connectionOffDescription':
    'You have a connection that can run a model, but it is disabled. Enable it in your model connections; nothing needs to be set up again.',
  'modelSource.connectionOffAction': 'Open model connections',
  'gettingStarted.enableModel': 'Enable your model connection',
  'modelSource.disabledTitle': 'Model connections are unavailable',
  'modelSource.disabledDescription':
    'The operator has disabled personal model connections for this deployment. Contact them to enable access before starting a task.',
  'modelSource.groupIncluded': 'Included · {name}',
  'modelSource.groupOwn': 'Your connection · {name}',
  'modelSource.recommended': 'Recommended',
  'modelSource.context': '{size} context',
  'modelSource.price': '{input} in / {output} out per 1M tokens',
  'modelSource.factsNote':
    'For included models, context sizes and prices are the provider’s listed values, and this deployment pays. An agent may use a smaller window on these models: Claude Code uses at most 200k.',
  'modelSource.personal': '{model} · {name}',
  'modelSource.personalUnknown': '{model} · personal connection',
  'modelSource.providedUnknown': '{model} · provided by this deployment',
  'modelSource.unavailable': '{label} (unavailable)',
  'modelSource.unavailableHint':
    '{label} cannot run with {runtime}, or its connection no longer offers it. Choose a model to continue.',
  'modelSource.inheritedUnavailable':
    'This task runs on {label}, which is unavailable. Choose a model for this run.',
  'modelSource.usageProvided':
    'Ran on a model this deployment provides, on the deployment’s own key.',
  'modelSource.steerQueued':
    'A different model is selected, so this message starts the next run instead of joining the run in progress.',
  'modelSource.sendNowMismatch':
    'This message uses a different model or source than the run in progress, so it starts its own next run.',
} as const;
