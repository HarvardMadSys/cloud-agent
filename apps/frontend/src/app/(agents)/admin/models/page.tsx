'use client';

import Link from 'next/link';
import { useCallback, useRef, useState } from 'react';

import { GearIcon } from '@/components/features/settings/icons';
import { useT } from '@/components/providers/LocaleProvider';
import { Button, buttonClass } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';
import { EmptyState } from '@/components/ui/EmptyState';
import { PlusIcon } from '@/components/ui/icons';
import { MovingRows } from '@/components/ui/MovingRows';
import { PageHeader } from '@/components/ui/PageHeader';
import type {
  OperatorModelConnection,
  OperatorModelConnectionList,
} from '@/lib/api/adminOperatorModels';
import { say } from '@/lib/i18n/translate';
import { useRefocus } from '@/lib/useRefocus';

import { AdminPage } from '../AdminPage';
import { Outlined } from '../outlines';
import { ReadNotice } from '../ReadNotice';
import { categoryTabKey } from '../settings/settingsOrganization';
import { AdminRequired } from '../shared';
import { ConnectionDialog } from './ConnectionDialog';
import { ConnectionOutline, ConnectionSection } from './ConnectionSection';
import { useConnections } from './useConnections';
import '@/lib/i18n/dictionaries/providedModels';
import '@/lib/i18n/dictionaries/modelConnections';

/** How owners sign in with a model provider, and which agents run on their own subscriptions. */
const MODEL_SETTINGS = `/admin/settings?tab=${categoryTabKey('Models')}`;

export default function AdminModelsPage() {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied) return <AdminRequired message="Provided models are visible to admins only." />;
  return <ModelsView onDenied={onDenied} />;
}

/** What stands between a saved connection and anyone using it. */
function DeploymentNotices({ list }: { list: OperatorModelConnectionList }) {
  const t = useT();
  return (
    <>
      {list.feature_enabled ? null : (
        <p role="status" className="mb-6 text-sm leading-6 text-secondary">
          {t('adminModels.featureOff')}
        </p>
      )}
      {list.relay_hosts === 0 ? (
        <Callout as="p" role="alert" className="mb-6 text-sm leading-6">
          {t('adminModels.noRelayHosts')}
        </Callout>
      ) : null}
    </>
  );
}

/**
 * Connections whose key stays on the control plane and which every admitted account may use. Their
 * models are whatever the provider lists for the key; the oldest enabled one is where new users
 * start.
 */
function ModelsView({ onDenied }: { onDenied: () => void }) {
  const t = useT();
  const { list, error, load, changed, removed } = useConnections(onDenied);
  /** The connection whose form is open, or a new one. */
  const [editing, setEditing] = useState<OperatorModelConnection | 'new' | null>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const refocus = useRefocus(title, title);

  const connections = list?.connections ?? [];
  const featureOff = list?.feature_enabled === false;
  return (
    <AdminPage section="models" translated>
      <PageHeader
        title={t('adminModels.tab')}
        titleRef={title}
        about={t('adminModels.description')}
        actions={
          <>
            <Link href={MODEL_SETTINGS} prefetch={false} className={buttonClass('secondary')}>
              <GearIcon />
              {t('adminModels.settings')}
            </Link>
            <Button
              look="primary"
              // The server refuses a new connection while model connections are off.
              disabled={featureOff}
              onClick={() => setEditing('new')}
            >
              <PlusIcon size={16} />
              {t('adminModels.add')}
            </Button>
          </>
        }
      />
      <ReadNotice
        translated
        error={error && say(t, error)}
        stale={list !== null}
        onRetry={() => void load()}
      />
      {(list || !error) && (
        <Outlined
          name="admin:models"
          loading={list === null}
          label={t('common.loading')}
          outline={<ConnectionOutline />}
        >
          {list ? <DeploymentNotices list={list} /> : null}
          {connections.length === 0 ? (
            <EmptyState className="py-4 text-sm">{t('adminModels.empty')}</EmptyState>
          ) : null}
          <MovingRows
            rows={list && connections.map((connection) => connection.id)}
            className="space-y-9 empty:hidden"
          >
            {connections.map((connection) => (
              <ConnectionSection
                key={connection.id}
                connection={connection}
                featureOff={featureOff}
                onEdit={() => setEditing(connection)}
                onChange={changed}
                onDelete={() => {
                  removed(connection.id);
                  refocus([]);
                }}
                onAccessDenied={onDenied}
              />
            ))}
          </MovingRows>
        </Outlined>
      )}
      {editing ? (
        <ConnectionDialog
          connection={editing === 'new' ? undefined : editing}
          onSaved={(saved) => {
            setEditing(null);
            if (saved) changed(saved);
          }}
          onCancel={() => setEditing(null)}
          onAccessDenied={onDenied}
        />
      ) : null}
    </AdminPage>
  );
}
