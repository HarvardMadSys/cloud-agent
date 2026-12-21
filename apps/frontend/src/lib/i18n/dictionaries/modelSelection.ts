export const modelSelectionEn = {
  'composer.chooseModel': 'Choose a model first',
  'composer.chooseModelPlaceholder': 'Choose model',
  'picker.search': 'Search…',
  'picker.noResults': 'No matching options',
  'composer.model': 'Model',
  'composer.reasoning': 'Reasoning',
  // The new task's one chip for the three, and the panel it opens
  'composer.runSettings': 'Agent, model and reasoning',
  // What the dot on that chip says, while new models are on offer and unseen.
  'composer.newModels.one': '1 new model available',
  'composer.newModels.other': '{count} new models available',
  // In that panel's model list, when no model runs the chosen agent.
  'composer.noModels': 'No model runs this agent yet.',
  'composer.reasoningForTurn': 'Reasoning for this run',
  'composer.modelForTurn': 'Model for this run',
  'effort.auto': 'Auto',
  'effort.autoOnly': 'Auto only',
  'effort.unknown':
    "This model's provider does not declare which reasoning levels it accepts, so it runs at the provider's default. Refresh its reasoning levels in Settings once the provider declares them.",
  'effort.unknownProvided':
    "This model's provider does not declare which reasoning levels it accepts, so it runs at the provider's default. This deployment provides the model, so its administrator refreshes the reasoning levels once the provider declares them.",
  'effort.unsupported':
    "This model's provider declares no reasoning level this agent can send, so it runs at the provider's default.",
  'effort.subscription':
    'On your own plan, this model runs at Auto: the agent chooses its own reasoning level.',
  'effort.dropped': '{level} is not offered for this model; reasoning is back on Auto.',
  // Before the level on the composer's Reasoning control: "Reasoning: Auto".
  'effort.prefix': 'Reasoning:',
  'effort.level.none': 'None',
  'effort.level.minimal': 'Minimal',
  'effort.level.low': 'Low',
  'effort.level.medium': 'Medium',
  'effort.level.high': 'High',
  'effort.level.xhigh': 'Extra high',
  'effort.level.max': 'Max',
  // A line under each agent in the composer's Agent menu: who makes it.
  'agent.about.antigravity': 'Google’s coding agent',
  'agent.about.claude-code': 'Anthropic’s coding agent',
  'agent.about.codex': 'OpenAI’s coding agent',
  'agent.about.grok': 'xAI’s coding agent',
  'agent.about.kilo': 'Open-source coding agent',
  'agent.about.muse': 'Meta’s coding agent',
  'agent.about.opencode': 'Open-source coding agent',
  'agent.about.pi': 'Open-source coding agent',
} as const;
