import { modelConnectionsEn } from './modelConnections';
import { modelSignInEn } from './modelSignIn';
import { modelSourcesEn } from './modelSources';
import { providedModelsEn } from './providedModels';

export const modelSelectionEn = {
  ...modelConnectionsEn,
  ...modelSignInEn,
  ...modelSourcesEn,
  ...providedModelsEn,
  'settings.model.title': 'Default model',
  'settings.model.description':
    'Choose a model for new tasks. You can change it for any individual task.',
  'settings.model.label': 'Default model',
  'settings.model.choose': 'Choose a model',
  'settings.model.reset': 'Reset to default',
  'settings.model.saving': 'Saving…',
  'settings.model.noneApplies':
    'Nothing is chosen for new tasks yet. Pick a model here or in the composer.',
  'settings.model.retired': '{model} (no longer available)',
  'settings.model.effective': 'New tasks start on {model}.',
  'settings.model.noModels': 'No model is available yet. A new task waits until one is offered.',
  'settings.model.loading': 'Loading your default model…',
  'settings.model.error': 'Could not load your default model.',
  'settings.model.saveError': 'Could not save. Your previous choice is unchanged.',
  'settings.model.retry': 'Try again',
  'composer.chooseModel': 'Choose a model first',
  'composer.chooseModelPlaceholder': 'Choose model',
  'picker.search': 'Search…',
  'picker.noResults': 'No matching options',
  'composer.model': 'Model',
  'composer.reasoning': 'Reasoning',
  'composer.reasoningForTurn': 'Reasoning for this turn',
  'effort.auto': 'Auto',
  'effort.autoOnly': 'Auto only',
  'effort.unknown':
    "This model's provider does not declare which reasoning levels it accepts, so it runs at the provider's default. Refresh its reasoning levels in Settings once the provider declares them.",
  'effort.unsupported':
    "This model's provider declares no reasoning level this agent can send, so it runs at the provider's default.",
  'effort.dropped': '{level} is not offered for this model; reasoning is back on Auto.',
} as const;
