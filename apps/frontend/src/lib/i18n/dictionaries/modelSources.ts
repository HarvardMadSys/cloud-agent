// How a model's source reads wherever a model is chosen or accounted for:
// the composers, the default-model card and a turn's usage line, and the
// getting-started step that sets one up.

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
  // Not with the other gettingStarted.* keys in en.ts and zh-CN.ts: both are at their line caps.
  'gettingStarted.enableModel': 'Enable your model connection',
  'modelSource.disabledTitle': 'Model connections are unavailable',
  'modelSource.disabledDescription':
    'The operator has disabled personal model connections for this deployment. Contact them to enable access before starting a task.',
  'modelSource.personal': '{model} · {name}',
  'modelSource.personalUnknown': '{model} · personal connection',
  'modelSource.providedUnknown': '{model} · provided by this deployment',
  'modelSource.unavailable': '{label} (unavailable)',
  'modelSource.unavailableHint':
    '{label} cannot run with {runtime}, or its connection no longer offers it. Choose a model to continue.',
  'modelSource.inheritedUnavailable':
    'This chat runs on {label}, which is unavailable. Choose a model for this turn.',
  'modelSource.usageExternal':
    'Ran on your own connection: your provider bills it, and its cost is not tracked here.',
  'modelSource.usageProvided':
    'Ran on a model this deployment provides, on the deployment’s own key.',
  'modelSource.steerQueued':
    'A different model is selected, so this message runs as the next turn instead of joining the running one.',
  'modelSource.sendNowMismatch':
    'This message uses a different model or source than the running turn, so it runs as its own next turn.',
} as const;
