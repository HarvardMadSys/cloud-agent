'use client';

import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import type { ModelSignInOffer } from '@/lib/api/modelConnections';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ModelConnectionsLink } from '@/components/features/settings/ModelConnectionsLink';
import { ModelSignInButton } from '@/components/features/settings/ModelSignInButton';
import { KeptModelsNotice } from './KeptModelsNotice';
import { leadingProvidedSource, modelSetupRequired } from './providedModels';

/**
 * Shown while nothing can run until the owner adds a connection of their own;
 * setup is actionable only where the deployment lets owners add one. A model
 * the deployment provides, and this owner can run, is enough: no notice then.
 * Where a provided source exists but offers this owner nothing, the notice
 * names it instead of suggesting a provider. Where the deployment offers a
 * provider to sign in to for a key, that comes first, and adding a connection
 * by hand stays beside it. An owner whose connection could run but is disabled
 * is asked to enable it: they have a connection already.
 */
type Translate = ReturnType<typeof useT>;

interface NoticeCopy {
  title: TranslationKey;
  description: string;
  /** The link to model connections, if this owner can act there. */
  action: TranslationKey | null;
  signIn: ModelSignInOffer | null;
}

function noticeCopy(config: AgentConfigApi, t: Translate): NoticeCopy {
  if (config.model_connections_enabled !== true) {
    return {
      title: 'modelSource.disabledTitle',
      description: t('modelSource.disabledDescription'),
      action: null,
      signIn: null,
    };
  }
  if (config.disabled_model_connections > 0) {
    // A connection of theirs could run once enabled: no new one is needed.
    return {
      title: 'modelSource.connectionOffTitle',
      description: t('modelSource.connectionOffDescription'),
      action: 'modelSource.connectionOffAction',
      signIn: null,
    };
  }
  const provided = leadingProvidedSource(config);
  const signIn = config.model_sign_in ?? null;
  const description = provided
    ? t('modelSource.setupDescriptionProvided', { name: provided.name })
    : signIn?.creates_account
      ? t('modelSignIn.setUpNoticeDescription')
      : signIn
        ? t('modelSignIn.noticeDescription', { name: signIn.name })
        : t('modelSource.setupDescription');
  return {
    title: 'modelSource.setupTitle',
    description,
    action: signIn ? 'modelSignIn.manual' : 'modelSource.setupAction',
    signIn,
  };
}

/**
 * What a new task's composer says about models: how to set one up while none
 * can run, and new ones the owner's provider keeps for this service.
 */
export function ModelNotices({ config }: { config: AgentConfigApi | null }) {
  return (
    <>
      <ModelConnectionNotice config={config} />
      <KeptModelsNotice config={config} />
    </>
  );
}

export function ModelConnectionNotice({ config }: { config: AgentConfigApi | null }) {
  const t = useT();
  if (!config || !modelSetupRequired(config)) return null;
  const copy = noticeCopy(config, t);
  return (
    <div role="status" className="my-3 min-w-0 space-y-2 rounded-xl border border-border p-4">
      <p className="text-sm font-medium">{t(copy.title)}</p>
      <p className="text-sm leading-6 text-muted">{copy.description}</p>
      {copy.signIn ? <ModelSignInButton offer={copy.signIn} /> : null}
      {copy.action ? (
        <ModelConnectionsLink className="ui-button ui-button-secondary inline-flex min-h-11 max-w-full items-center whitespace-normal">
          {t(copy.action)}
        </ModelConnectionsLink>
      ) : null}
    </div>
  );
}
