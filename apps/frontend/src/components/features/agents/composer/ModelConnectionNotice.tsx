'use client';

import { buttonClass } from '@/components/ui/Button';
import { useT } from '@/components/providers';
import { useFirstRun } from '@/components/features/agents/composer/firstRun';
import type { AgentConfigApi } from '@/lib/api/agents';
import type { ModelSignInOffer } from '@/lib/api/modelConnections';
import type { TranslationKey } from '@/lib/i18n/translate';
import { DeferredModelSetupProgress } from '@/components/features/agents/models/DeferredModelSetupProgress';
import { ModelConnectionsLink } from '@/components/features/agents/models/ModelConnectionsLink';
import { ModelSignInButton } from '@/components/features/agents/models/ModelSignInButton';
import { useModelSetup } from '@/components/features/agents/models/modelSetup';
import { leadingProvidedSource } from '@/components/features/agents/models/providedModels';

/** Shown while nothing can run until the owner adds a connection of their own or enables one. */
type Translate = ReturnType<typeof useT>;

interface NoticeCopy {
  title: TranslationKey;
  description: string;
  action: TranslationKey | null;
  signIn: ModelSignInOffer | null;
}

function noticeCopy(config: AgentConfigApi, newcomer: boolean, t: Translate): NoticeCopy {
  if (config.model_connections_enabled !== true) {
    return {
      title: 'modelSource.disabledTitle',
      description: t('modelSource.disabledDescription'),
      action: null,
      signIn: null,
    };
  }
  if (config.disabled_model_connections > 0) {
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
        : t(newcomer ? 'modelSource.setupDescriptionFirst' : 'modelSource.setupDescription');
  return {
    title: 'modelSource.setupTitle',
    description,
    action: signIn ? 'modelSignIn.manual' : 'modelSource.setupAction',
    signIn,
  };
}

export function ModelConnectionNotice({
  config,
  setupStays = false,
}: {
  config: AgentConfigApi | null;
  /** Say how far a setup is to its end, not only until something can run. */
  setupStays?: boolean;
}) {
  const t = useT();
  const { setup } = useModelSetup();
  const { newcomer } = useFirstRun();
  if (!config) return null;
  if (setup && (setupStays || config.model_connection_required)) {
    return (
      <div className="my-3 min-w-0 rounded-xl border border-border p-4">
        <DeferredModelSetupProgress setup={setup} />
      </div>
    );
  }
  if (!config.model_connection_required) return null;
  const copy = noticeCopy(config, newcomer, t);
  return (
    <div role="status" className="my-3 min-w-0 space-y-2 rounded-xl border border-border p-4">
      <p className="text-sm font-medium">{t(copy.title)}</p>
      <p className="text-sm leading-6 text-secondary">{copy.description}</p>
      {copy.signIn ? <ModelSignInButton offer={copy.signIn} /> : null}
      {copy.action ? (
        <ModelConnectionsLink
          className={`${buttonClass('secondary')} max-w-full whitespace-normal`}
        >
          {t(copy.action)}
        </ModelConnectionsLink>
      ) : null}
    </div>
  );
}
