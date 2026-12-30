'use client';

import Link from 'next/link';
import { useCallback, useState } from 'react';

import { GearIcon } from '@/components/features/settings/icons';
import { LandsAgain, useDrawn } from '@/components/ui/BelowRead';
import { Bone } from '@/components/ui/Bone';
import { buttonClass } from '@/components/ui/Button';
import { Outlined } from '@/components/ui/Outlined';
import { PageHeader } from '@/components/ui/PageHeader';

import { useAdminView } from '../adminKept';
import { AdminPage } from '../AdminPage';
import { securityChecks } from '../reads/overview';
import { adminGrants, administrators } from '../reads/security';
import { AdminRequired } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { AdministratorList } from './AdministratorList';
import { AdminTokens, useAdminTokens } from './AdminTokens';
import { Checks } from './Checks';
import { SignInRecords } from './SignInRecords';

const SECTIONS = 'flex flex-col gap-9';

export default function AdminSecurityPage() {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied) return <AdminRequired message="Security is visible to admins only." />;
  return <SecurityView onDenied={onDenied} />;
}

function SecurityOutline() {
  return (
    <div className={SECTIONS}>
      {[6, 2, 3, 1].map((rows, section) => (
        <div key={section}>
          <div className="flex h-[41px] items-center border-b border-border">
            <Bone className="h-3 w-24" />
          </div>
          {Array.from({ length: rows }, (_, row) => (
            <div key={row} className="flex h-[45px] items-center gap-6 border-b border-border/60">
              <Bone className="h-2.5 w-20" />
              <Bone className="h-2.5 w-52 max-w-[50%]" />
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

function SecurityView({ onDenied }: { onDenied: () => void }) {
  const checks = useAdminRead(useAdminView(securityChecks), 0, onDenied);
  const people = useAdminRead(useAdminView(administrators), 0, onDenied);
  const grants = useAdminRead(useAdminView(adminGrants), 0, onDenied);
  const tokens = useAdminTokens(onDenied);
  const aboveTokens = checks.answered && people.answered && grants.answered;
  const aboveRecords = aboveTokens && (tokens.list !== null || tokens.error !== null);
  // Each list pushes the next ones down, so they are drawn together.
  const drawn = useDrawn(aboveRecords);

  return (
    <AdminPage section="security">
      <PageHeader
        title="Security"
        beside
        actions={
          <Link href="/admin/settings" prefetch={false} className={buttonClass('secondary')}>
            <GearIcon />
            <span className="max-sm:sr-only">Settings</span>
          </Link>
        }
      />
      <Outlined
        name="admin:security"
        loading={!drawn}
        label="Loading security…"
        outline={<SecurityOutline />}
        className={SECTIONS}
      >
        <Checks checks={checks.data} error={checks.error} onRetry={checks.retry} />
        <AdministratorList
          read={people.data}
          grants={grants.data}
          error={people.error}
          onRetry={people.retry}
          datesError={grants.error}
          onRetryDates={grants.retry}
        />
        <LandsAgain ready={aboveTokens}>
          <AdminTokens {...tokens} />
        </LandsAgain>
        <LandsAgain ready={aboveRecords}>
          <SignInRecords />
        </LandsAgain>
      </Outlined>
    </AdminPage>
  );
}
