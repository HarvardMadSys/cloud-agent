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
  // The Model menu's headings: who runs a model, by its source's name.
  'modelSource.groupIncluded': 'Included · {name}',
  'modelSource.groupOwn': 'Your connection · {name}',
  // Beside a provided model its administrator recommends.
  'modelSource.recommended': 'Recommended',
  // Under a provided model, what its provider lists, joined by " · ".
  'modelSource.context': '{size} context',
  'modelSource.price': '{input} in / {output} out per 1M tokens',
  // Under a list that shows either. The list may end with the owner's own
  // connections or plans, so it names the models it is about, as their heading does.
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
