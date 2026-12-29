import { english } from '../english';

// Nothing here names a provider: the connection's own name is the only one shown.

export const providedModelsEn = english({
  'provided.title': 'Available models',
  'adminModels.settings': 'Settings',
  'adminModels.close': 'Close',
  'adminModels.description':
    'Every account with access can run tasks on these connections without a key of its own. New accounts start on the first model of the oldest connection that is on. A connection offers every model the provider lists for its key, and nothing here limits what accounts spend: choose the models and set a budget on the key at the provider.',
  'adminModels.featureOff':
    'Model connections are switched off on this deployment, so nothing here is offered to anyone and no connection can be added or turned on.',
  'adminModels.noRelayHosts':
    'No server can run provided models yet: tasks on them wait until a server that reaches the model relay is enrolled.',
  'adminModels.add': 'Add connection',
  'adminModels.empty': 'No model connections yet.',
  'adminModels.search.label': 'Provided models',
  'adminModels.search.description':
    'Connections this deployment offers to every account, with the models their keys list.',
  'adminModels.search.open': 'Open {label} in {section}',
  'adminModels.error.nameTaken': 'Another connection already has this name.',
  'adminModels.error.modelTaken':
    'This key lists {model}, which {name} already provides. A model can be provided by only one connection: limit one of the keys at the provider so they do not overlap.',
  'adminModels.error.notFound':
    'This connection no longer exists. Reload the page to see the current list.',
  'adminModels.error.featureOff':
    'Model connections are switched off on this deployment. Switch them on before adding, verifying or turning on a connection.',
  'adminModels.error.generic': 'The request failed. Try again.',
  'adminModels.invalid.name': 'Enter a name of up to 64 characters.',
  'adminModels.invalid.keyAgain': 'Enter the API key again for the new Base URL.',
  'adminModels.error.keyRequired':
    'Enter the API key again to save a changed Base URL: the saved key is sent only to the Base URL it was saved with.',
  'adminModels.form.addTitle': 'Add a model connection',
  'adminModels.form.add': 'Check and add',
  'adminModels.form.edit': 'Edit {name}',
  'adminModels.form.name': 'Name',
  'adminModels.form.nameHint': 'Every account sees this name in the model picker.',
  'adminModels.form.keyHint':
    'Use a key made for this deployment. It is encrypted, never shown again and never sent to a sandbox.',
  'adminModels.form.verifying':
    'Reading its models and checking each one, which can take up to four minutes. Keep this page open.',
  'adminModels.form.createNote':
    'Each model is checked with a few small requests, which the provider may bill. The connection starts off.',
  'adminModels.form.verifyNote':
    'Every model is checked again with a few small requests, which the provider may bill.',
  'adminModels.accounts.account': 'Account',
  'adminModels.accounts.model': 'Model',
  'adminModels.table.label': 'Models of {name}',
  'adminModels.table.price': 'Price per million, in / out',
  'adminModels.table.agents': 'Agents',
  'adminModels.usage.title': 'Usage by day',
  'adminModels.usage.of': 'Usage by day of {name}',
  'adminModels.usage.table': 'Usage by day, account and model',
  'adminModels.usage.description':
    'Usage per account, model and UTC day, as the provider’s answers reported it. Cost is an estimate at the prices the provider listed at the time, not its bill; a model with no listed price has none. Input tokens include the cached ones. A request marked as estimated had an answer that named no usage.',
  'adminModels.usage.from': 'From (UTC day)',
  'adminModels.usage.to': 'To (UTC day)',
  'adminModels.usage.show': 'Show usage',
  'adminModels.usage.loading': 'Loading…',
  'adminModels.usage.invalid': 'Choose a first day that is not after the last day.',
  'adminModels.usage.empty': 'No usage was recorded in these days.',
  'adminModels.usage.day': 'Day (UTC)',
  'adminModels.usage.requests': 'Requests',
  'adminModels.usage.tokens': 'Tokens',
  'adminModels.usage.inputTokens': 'Input tokens',
  'adminModels.usage.cachedTokens': 'Cached tokens',
  'adminModels.usage.outputTokens': 'Output tokens',
  'adminModels.usage.cost': 'Cost',
  'adminModels.usage.estimatedCost': 'Estimated cost',
  'adminModels.usage.leavesOut': 'The cost leaves out models without a listed price.',
  'adminModels.usage.costByDay': 'Estimated cost per day',
  'adminModels.usage.estimated': '{count} estimated',
  'adminModels.usage.cacheWritten': '{count} written to cache',
  'adminModels.usage.truncated':
    'More rows matched than are shown. Choose a shorter range to see the rest.',
  'adminModels.card.enableFeatureOff':
    'It cannot be turned on while model connections are switched off on this deployment.',
  'adminModels.card.keyRefused':
    'The provider has refused the stored API key since {since}. Requests on this connection fail until a working key is saved.',
  'adminModels.card.on': 'On',
  'adminModels.card.off': 'Off',
  'adminModels.card.turnOn': 'Turn on',
  'adminModels.card.turnOff': 'Turn off',
  'adminModels.card.actions': 'Actions for {name}',
  'adminModels.card.weekCost': 'Estimated cost in the last 7 days: {cost}',
  'adminModels.card.weekCostMore': 'Estimated cost in the last 7 days: more than {cost}',
  'adminModels.card.weekPricedOnly': '{text}, only models with a listed price',
  'adminModels.card.weekRequests': 'Requests in the last 7 days: {count}',
  'adminModels.card.weekRequestsMore': 'Requests in the last 7 days: more than {count}',
  'adminModels.card.weekUnread': 'Could not read the last 7 days',
  'adminModels.card.deleteTitle': 'Delete {name}?',
  'adminModels.card.deleteText':
    'Agent processes running on it stop for every account, and tasks that used it will need another model. This does not revoke the key at the provider.',
  'adminModels.card.offTitle': 'Turn off {name}?',
  'adminModels.card.offText':
    'Agent processes running on it stop for every account, and no turn can start on it until it is turned on again.',
  'adminModels.error.listingFailed':
    'The provider’s model list could not be read with this key. Check the Base URL and the key: the provider must list its models at the Base URL’s /models.',
  'adminModels.error.listingEmpty': 'The provider lists no model for this key.',
  'adminModels.error.listingTooLong':
    'The provider lists more models for this key than one connection can offer. Limit the key at the provider to the models this deployment should provide.',
  'adminModels.card.refresh': 'Read models again',
  'adminModels.card.refreshing': 'Reading its models…',
  'adminModels.card.priceInOut': 'Per million tokens: input {input}, output {output}',
  'adminModels.card.priceCacheRead': 'cached input {amount}',
  'adminModels.card.priceCacheWrite': 'cache writes {amount}',
  'adminModels.card.noListedPrice': 'No listed price',
  'adminModels.error.noneUsable':
    'Not saved: no model the provider lists for this key could be verified for any agent.',
  'adminModels.form.notVerified': 'No agent could use this model.',
  'adminModels.card.notUsable': 'No agent can use this model, so it is offered to nobody.',
  'adminModels.notes.intro':
    'Users see a note under the model’s name in the Model menu of New task, and Recommended beside the models you recommend.',
  'adminModels.notes.title': 'Notes for users',
  'adminModels.notes.shown': 'Note for users: {description}',
  'adminModels.notes.description': 'Note for {model}',
  'adminModels.notes.placeholder': 'A few words, such as “Fast”',
  'adminModels.notes.recommended': 'Recommended',
  'adminModels.notes.recommendedLabel': 'Recommend {model}',
  'adminModels.notes.saved': 'Saved. Users see the notes the next time they open New task.',
  'adminModels.error.noteUnknownModel':
    'A model with a note is no longer listed for this key. Reload the page and try again.',
} as const);
