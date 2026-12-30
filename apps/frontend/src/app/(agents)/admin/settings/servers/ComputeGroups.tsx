import { useEffect, type ComponentProps } from 'react';

import { ChoiceList } from '@/components/features/admin/values/SettingControl';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useDrawn } from '@/components/ui/BelowRead';
import { ChoiceListField } from '@/components/ui/ChoiceListField';

import { useAdminView } from '../../adminKept';
import { serverSetup } from '../../reads/connections';
import { useAdminRead } from '../../useAdminRead';
import type { ServerChoices } from '../choices';
import { SubjectGroups, SubjectRead } from '../SubjectGroups';
import { autoScalingParts, serversParts, type ComputeParts } from './parts';

ChoiceList.provide(ChoiceListField);

export interface ComputeGroupsProps extends Omit<ComponentProps<typeof SubjectGroups>, 'parts'> {
  servers: ServerChoices;
  compute: ComputeParts;
}

/** Begins the read that the settings of new servers wait for. */
export function SetupAhead() {
  const account = useSignedInAccount();
  useEffect(() => void serverSetup.preload(account), [account]);
  return null;
}

/**
 * The settings of new servers. The rows over them are as high as what they say of the accounts, the
 * keys and the setup, so all of it is drawn once these are read.
 */
function NewServers({ compute, ...groups }: Omit<ComputeGroupsProps, 'servers'>) {
  const { settings } = groups;
  // Another revision may ask for another setup.
  const revision = settings.configuration?.documents.compute?.revision ?? 0;
  const setup = useAdminRead(useAdminView(serverSetup), revision, compute.onDenied);
  const drawn = useDrawn(setup.answered);
  return (
    <SubjectRead loading={!drawn}>
      <SubjectGroups {...groups} parts={serversParts(settings, compute, setup)} />
    </SubjectRead>
  );
}

/** The settings of new servers, or those of auto-scaling, with what stands beside them. */
export function ComputeGroups({ servers, compute, ...groups }: ComputeGroupsProps) {
  if (groups.subject.key === 'servers') return <NewServers {...groups} compute={compute} />;
  const parts = autoScalingParts(groups.settings, servers, compute);
  return <SubjectGroups {...groups} parts={parts} />;
}
