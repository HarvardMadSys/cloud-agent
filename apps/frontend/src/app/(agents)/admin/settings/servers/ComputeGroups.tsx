import type { ComponentProps } from 'react';

import { ChoiceList } from '@/components/features/admin/values/SettingControl';
import { ChoiceListField } from '@/components/ui/ChoiceListField';

import type { ServerChoices } from '../choices';
import { SubjectGroups } from '../SubjectGroups';
import { autoScalingParts, serversParts, type ComputeParts } from './parts';

ChoiceList.provide(ChoiceListField);

export interface ComputeGroupsProps extends Omit<ComponentProps<typeof SubjectGroups>, 'parts'> {
  servers: ServerChoices;
  compute: ComputeParts;
}

/** The settings of new servers, or those of auto-scaling, with what stands beside them. */
export function ComputeGroups({ servers, compute, ...groups }: ComputeGroupsProps) {
  const { subject, settings } = groups;
  const parts =
    subject.key === 'servers'
      ? serversParts(settings, compute)
      : autoScalingParts(settings, servers, compute);
  return <SubjectGroups {...groups} parts={parts} />;
}
