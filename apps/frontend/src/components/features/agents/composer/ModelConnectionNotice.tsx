'use client';

import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import type { ModelSignInOffer } from '@/lib/api/modelConnections';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ModelConnectionsLink } from '@/components/features/settings/ModelConnectionsLink';
import { ModelSignInButton } from '@/components/features/settings/ModelSignInButton';
import { leadingProvidedSource } from './providedModels';

/** Shown while nothing can run until the owner adds a connection of their own or enables one. */
type Translate = ReturnType<typeof useT>;

interface NoticeCopy {
  title: TranslationKey;
  description: string;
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

export function ModelConnectionNotice({ config }: { config: AgentConfigApi | null }) {
  const t = useT();
  if (!config?.model_connection_required) return null;
  const copy = noticeCopy(config, t);
  return (
    <div role="status" className="my-3 min-w-0 space-y-2 rounded-xl border border-border p-4">
      <p className="text-sm font-medium">{t(copy.title)}</p>
      <p className="text-sm leading-6 text-secondary">{copy.description}</p>
      {copy.signIn ? <ModelSignInButton offer={copy.signIn} /> : null}
      {copy.action ? (
        <ModelConnectionsLink className="ui-button ui-button-secondary max-w-full whitespace-normal [@media(pointer:coarse)]:min-h-11">
          {t(copy.action)}
        </ModelConnectionsLink>
      ) : null}
    </div>
  );
}
