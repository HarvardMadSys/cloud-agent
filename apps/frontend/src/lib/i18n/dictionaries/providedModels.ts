// Models a deployment provides: the read-only list an owner sees in
// Settings → Models (`provided.*`), and the Admin → Settings → Models section
// where an administrator sets them up (`adminModels.*`). Nothing here names a
// provider or a deployment: the connection's own name is the only name shown.
// The owner's list says nothing of where its models come from: `provided.title`
// is its accessible name, and is not drawn.
//
// Amounts are US dollars, written by `@/lib/money` (`{amount}`, `{input}`,
// `{output}`): a price per million tokens, as the provider's listing gives it.

export const providedModelsEn = {
  'provided.title': 'Available models',
  'adminModels.tab': 'Models',
  'adminModels.section':
    'Models this deployment provides to every account, sign-in at a model provider for an owner’s own key, and the subscriptions owners may bring.',
  'adminModels.title': 'Models this deployment provides',
  'adminModels.description':
    'Connections every admitted account can run tasks on with no setup of its own. Add one with a name, a Base URL and an API key: it offers every model the provider lists for that key, so choose the models, and cap the spending, on the key at the provider. The key stays on the control plane and never enters a sandbox. Accounts with no history start on the oldest enabled connection’s first model.',
  'adminModels.featureOff':
    'Model connections are switched off on this deployment. Nothing here is offered to anyone, and a connection cannot be added, verified or enabled until they are switched on.',
  'adminModels.noRelayHosts':
    'No server can run provided models yet. A run on one waits until a server that reaches the model relay is enrolled.',
  'adminModels.add': 'Add a provided connection',
  'adminModels.empty': 'No provided connections yet.',
  'adminModels.search.label': 'Provided models',
  'adminModels.search.description':
    'Connections this deployment offers to every account, with the models their keys list.',
  'adminModels.search.open': 'Open {label} in {section}',
  'adminModels.error.nameTaken': 'Another provided connection already has this name.',
  'adminModels.error.modelTaken':
    'This key lists {model}, which {name} already provides. A model can be provided by only one connection: limit one of the keys at the provider so they do not overlap.',
  'adminModels.error.notFound':
    'This connection no longer exists. Reload the page to see the current list.',
  'adminModels.error.featureOff':
    'Model connections are switched off on this deployment. Switch them on before adding, verifying or enabling a provided connection.',
  'adminModels.error.generic': 'The request failed. Try again.',
  'adminModels.invalid.name': 'Enter a name of up to 64 characters.',
  'adminModels.invalid.keyAgain': 'Enter the API key again for the new Base URL.',
  'adminModels.error.keyRequired':
    'Enter the API key again to save a changed Base URL: the saved key is sent only to the Base URL it was saved with.',
  'adminModels.form.addTitle': 'New provided connection',
  'adminModels.form.editTitle': 'Edit provided connection',
  'adminModels.form.name': 'Name',
  'adminModels.form.nameHint': 'Shown to every account in the model picker.',
  'adminModels.form.keyHint':
    'Write-only: it is encrypted, never shown again and never sent to a sandbox. Use a key dedicated to this deployment: the connection offers every model the provider lists for it, and nothing here limits what accounts spend, so set the models and a budget on the key at the provider.',
  'adminModels.form.keyAgainHint':
    'The Base URL changed, so enter the API key again: the saved key is sent only to the Base URL it was saved with.',
  'adminModels.form.verifying':
    'Reading the provider’s models for this key and verifying each one… this can take up to four minutes. Keep this page open.',
  'adminModels.form.createNote':
    'Saving reads the models the provider lists for this key and verifies each with a few small requests the provider may bill. A model no agent can use is kept and offered to nobody. The connection is saved disabled: enable it from its card.',
  'adminModels.form.verifyNote':
    'A new key or Base URL reads the provider’s models again and verifies each with the provider before anything is saved, with a few small requests it may bill.',
  'adminModels.accounts.account': 'Account',
  'adminModels.accounts.model': 'Model',
  'adminModels.usage.title': 'Usage',
  'adminModels.usage.description':
    'What each account used per UTC day and model, as the provider’s answers reported it. Cost is the tokens each answer said it used, at the prices the provider listed for the model at the time: an estimate, not the provider’s bill, and nothing is limited by it. Input tokens include the cached ones.',
  'adminModels.usage.showSection': 'Show usage by day',
  'adminModels.usage.hide': 'Hide usage',
  'adminModels.usage.from': 'From (UTC day)',
  'adminModels.usage.to': 'To (UTC day)',
  'adminModels.usage.show': 'Show usage',
  'adminModels.usage.loading': 'Loading…',
  'adminModels.usage.invalid': 'Choose a first day that is not after the last day.',
  'adminModels.usage.empty': 'No usage was recorded in these days.',
  'adminModels.usage.day': 'Day (UTC)',
  'adminModels.usage.requests': 'Requests',
  'adminModels.usage.inputTokens': 'Input tokens',
  'adminModels.usage.cachedTokens': 'Cached tokens',
  'adminModels.usage.outputTokens': 'Output tokens',
  'adminModels.usage.cost': 'Cost',
  'adminModels.usage.estimated': '{count} estimated',
  'adminModels.usage.cacheWritten': '{count} written to cache',
  'adminModels.usage.estimatedNote':
    'Estimated: the provider’s answer named no usage, or was cut short before it could, so the request was recorded as an estimate of its input and of the output it had produced.',
  'adminModels.usage.truncated':
    'More rows matched than are shown. Choose a shorter range to see the rest.',
  'adminModels.card.enableFeatureOff':
    'It cannot be enabled while model connections are switched off on this deployment.',
  'adminModels.card.keyRefused':
    'The provider has refused the stored API key since {since}. Requests on this connection fail until a working key is saved.',
  'adminModels.card.confirmDelete':
    'Delete {name}? Agent processes running on it stop for every account, and tasks that used it will need another model. This does not revoke the key at the provider.',
  'adminModels.card.delete': 'Delete {name}',
  'adminModels.card.disable': 'Disable {name}',
  'adminModels.card.confirmDisable':
    'Disable {name}? Agent processes running on it stop for every account, and no run can start on it until it is enabled again.',
  'adminModels.error.listingFailed':
    'The provider’s model list could not be read with this key. Check the Base URL and the key: the provider must list its models at the Base URL’s /models.',
  'adminModels.error.listingEmpty': 'The provider lists no model for this key.',
  'adminModels.error.listingTooLong':
    'The provider lists more models for this key than one connection can offer. Limit the key at the provider to the models this deployment should provide.',
  'adminModels.card.modelsFromKey':
    'The models the provider lists for this key. Change them on the key at the provider, then read them again here.',
  'adminModels.card.refresh': 'Read models again',
  'adminModels.card.refreshing': 'Reading the provider’s models and verifying new ones…',
  'adminModels.card.priceInOut': 'Per million tokens: input {input}, output {output}',
  'adminModels.card.priceCacheRead': 'cached input {amount}',
  'adminModels.card.priceCacheWrite': 'cache writes {amount}',
  'adminModels.card.noListedPrice': 'No listed price',
  'adminModels.card.unpricedNote':
    'The provider lists no price for {models}: their use is recorded in tokens, with no cost.',
  'adminModels.error.noneUsable':
    'Not saved: no model the provider lists for this key could be verified for any agent.',
  'adminModels.form.notVerified': 'No agent could use this model.',
  'adminModels.card.notUsable': 'No agent can use this model, so it is offered to nobody.',
  'adminModels.notes.show': 'Describe models for accounts',
  'adminModels.notes.hide': 'Hide model descriptions',
  'adminModels.notes.intro':
    'Every account sees a model’s description under it in the Model menu of New task, and Recommended beside each model you recommend. Keep a description to a few words, at most {max} characters, such as “Fast” or “Strongest”. A model without one is shown by its name alone.',
  'adminModels.notes.description': 'Description of {model}',
  'adminModels.notes.placeholder': 'A few words, such as “Fast”',
  'adminModels.notes.recommended': 'Recommended',
  'adminModels.notes.recommendedLabel': 'Recommend {model}',
  'adminModels.notes.save': 'Save descriptions',
  'adminModels.notes.saved': 'Saved. Accounts see them the next time they open New task.',
  'adminModels.error.noteUnknownModel':
    'A model you described is no longer listed for this key. Reload the page and try again.',
} as const;
