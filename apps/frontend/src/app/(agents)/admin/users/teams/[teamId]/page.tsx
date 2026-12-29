"use client";
// Admin → Users → Teams → one team: its members past and present, the requests waiting on its
// owner, its invitation links and its history. Nothing is changed here. A member who can no longer
// use Agent shows why in place of the plain membership, and an owner who cannot is said first.
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useMemo, useState } from "react";
import { ListArea, ListStale } from "@/components/features/admin/list/ListHead";
import {
  ListTable,
  RowLine,
  type ListColumn,
} from "@/components/features/admin/list/ListTable";
import { PHONE_LINE } from "@/components/features/admin/list/listFolds";
import { ListWordsProvider } from "@/components/features/admin/list/listWords";
import { useLocale, useT } from "@/components/providers/LocaleProvider";
import { BackLink } from "@/components/ui/BackLink";
import { EmptyState } from "@/components/ui/EmptyState";
import { Fact, Facts } from "@/components/ui/Facts";
import { PageHeader } from "@/components/ui/PageHeader";
import { RefreshButton } from "@/components/ui/RefreshButton";
import { Section } from "@/components/ui/Section";
import { StatusText } from "@/components/ui/StatusText";
import {
  listAdminTeamAudit,
  personName,
  type AdminTeamAuditEvent,
  type AdminTeamDetail,
  type AdminTeamMember,
  type AdminTeamPerson,
  type AdminTeamSummary,
} from "@/lib/api/adminTeams";
import type { TranslationKey, Translator } from "@/lib/i18n/translate";
import { AccountName } from "../../../accountNames";
import { AdminPage } from "../../../AdminPage";
import { useAdminView } from "../../../adminKept";
import {
  DETAIL_COLUMN,
  DETAIL_LINK,
  DetailLines,
  FINE_PRINT,
} from "../../../console";
import { LoadMore } from "../../../CursorList";
import { GroupOutline, Outlined } from "../../../outlines";
import { ReadNotice } from "../../../ReadNotice";
import { team as teamRead, type TeamRead } from "../../../reads/teams";
import { AdminRequired, Time } from "../../../shared";
import { useCursorPages, type CursorPages } from "../../../useCursorPages";
import { ListedTime } from "../../ListedTime";
import { useMoreWords, useUsersListWords } from "../../listWords";
import { describeTeamEvent } from "../describe";
import {
  cannotAct,
  NAME_TARGET,
  OwnerNotice,
  OwnerStanding,
  Standing,
} from "../standing";

const ROLES: Record<AdminTeamMember["role"], TranslationKey> = {
  owner: "adminTeams.role.owner",
  admin: "adminTeams.role.admin",
  member: "adminTeams.role.member",
};

/** A membership's state: why an active member's account cannot act, else its own. */
function MemberState({ member }: { member: AdminTeamMember }) {
  const t = useT();
  if (member.state !== "active")
    return (
      <span className="text-secondary">
        {t(member.state === "left" ? "adminTeams.left" : "adminTeams.removed")}{" "}
        <ListedTime value={member.departed_at} />
      </span>
    );
  if (cannotAct(member.standing))
    return <Standing standing={member.standing} />;
  return t("adminTeams.role.member");
}

/**
 * Someone in the team. Until the account is read, the name the team has for them stands in.
 * `withState` is off where the page says why they cannot act itself.
 */
function Person({
  person,
  withState = true,
}: {
  person: AdminTeamPerson;
  withState?: boolean;
}) {
  return (
    <AccountName
      id={person.user_id}
      recorded={personName(person) ?? person.email}
      withState={withState}
      localized
    />
  );
}

const memberKey = (member: AdminTeamMember) => member.user_id;

function memberColumns(t: Translator): ListColumn<AdminTeamMember>[] {
  return [
    {
      key: "user",
      label: t("adminTeams.user"),
      cell: (member) => (
        <>
          <span className={NAME_TARGET}>
            <Person person={member} withState={member.state !== "active"} />
          </span>
          <RowLine className={PHONE_LINE}>
            {t(ROLES[member.role])} · {t("adminTeams.joined")}{" "}
            <ListedTime value={member.joined_at} />
          </RowLine>
        </>
      ),
    },
    {
      key: "role",
      label: t("adminTeams.role"),
      folds: "phone",
      width: "w-[16%]",
      cell: (member) => t(ROLES[member.role]),
    },
    {
      key: "state",
      label: t("adminTeams.state"),
      width: "w-[26%] list-phone:w-[40%]",
      cell: (member) => <MemberState member={member} />,
    },
    {
      key: "joined",
      label: t("adminTeams.joined"),
      folds: "phone",
      end: true,
      width: "w-[20%]",
      cell: (member) => (
        <span className="text-muted">
          <ListedTime value={member.joined_at} />
        </span>
      ),
    },
  ];
}

/** Those still in the team first, then those who left or were removed. */
function Members({ detail }: { detail: AdminTeamDetail }) {
  const t = useT();
  const { team, members, departed_member_count: gone } = detail;
  const columns = useMemo(() => memberColumns(t), [t]);
  const active = members.filter((member) => member.state === "active");
  const departed = members.filter((member) => member.state !== "active");
  return (
    <Section
      id="team-members"
      title={t("adminTeams.membersTitle", { count: active.length })}
      actions={
        // A deleted team has none in People.
        team.state === "active" && (
          <Link
            href={`/admin/users?team=${encodeURIComponent(team.id)}`}
            className={`text-sm ${DETAIL_LINK}`}
          >
            {t("adminTeams.showInPeople")}
          </Link>
        )
      }
    >
      <ListArea>
        <ListTable
          name="admin:team-members"
          label={t("adminTeams.members")}
          what={t("adminTeams.what.members")}
          columns={columns}
          rowKey={memberKey}
          rows={[...active, ...departed]}
          loading={false}
          empty={<p>{t("adminTeams.none.members")}</p>}
        />
      </ListArea>
      {gone > departed.length && (
        <p className={`pt-2 ${FINE_PRINT}`}>
          {t("adminTeams.departedShown", {
            shown: departed.length,
            count: gone,
          })}
        </p>
      )}
    </Section>
  );
}

const ROW =
  "flex flex-wrap items-center justify-between gap-x-6 gap-y-1 border-b border-border/60 py-2.5 text-sm leading-5";

/** The list holds the oldest requests only; the team's count is of all of them. */
function JoinRequests({ detail }: { detail: AdminTeamDetail }) {
  const t = useT();
  const { join_requests: requests } = detail;
  const waiting = detail.team.pending_request_count;
  return (
    <Section
      id="team-requests"
      title={t("adminTeams.waitingTitle", { count: waiting })}
    >
      {requests.length ? (
        <ul>
          {requests.map((request) => (
            <li key={request.id} className={`${ROW} ${NAME_TARGET}`}>
              <Person person={request} />
              <span className="text-muted">
                {t("adminTeams.asked")}{" "}
                <ListedTime value={request.created_at} /> ·{" "}
                {t("adminTeams.expires")}{" "}
                <ListedTime value={request.expires_at} />
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState>{t("adminTeams.none.requests")}</EmptyState>
      )}
      {requests.length > 0 && waiting > requests.length && (
        <p className={`pt-2 ${FINE_PRINT}`}>
          {t("adminTeams.requestsShown", {
            shown: requests.length,
            count: waiting,
          })}
        </p>
      )}
    </Section>
  );
}

const eventKey = (event: AdminTeamAuditEvent) => String(event.id);

function eventColumns(t: Translator): ListColumn<AdminTeamAuditEvent>[] {
  return [
    {
      key: "event",
      label: t("adminTeams.change"),
      cell: (event) => (
        <>
          {describeTeamEvent(event, t)}
          <span
            className={`mt-1 [@media(pointer:coarse)]:mt-3 ${NAME_TARGET} ${PHONE_LINE}`}
          >
            <Person person={event.actor} />
          </span>
        </>
      ),
    },
    {
      key: "by",
      label: t("adminTeams.by"),
      folds: "phone",
      width: "w-[32%]",
      cell: (event) => <Person person={event.actor} />,
    },
    {
      key: "when",
      label: t("adminTeams.when"),
      end: true,
      width: "w-[20%] list-phone:w-[42%]",
      cell: (event) => (
        <span className="text-muted">
          <ListedTime value={event.created_at} />
        </span>
      ),
    },
  ];
}

function History({
  page,
  list,
}: {
  page: TeamRead;
  list: CursorPages<TeamRead>;
}) {
  const t = useT();
  const words = useMoreWords(t("adminTeams.what.events"));
  const columns = useMemo(() => eventColumns(t), [t]);
  return (
    <Section id="team-history" title={t("adminTeams.history")}>
      <ListArea>
        <ListTable
          name="admin:team-history"
          label={t("adminTeams.history")}
          what={t("adminTeams.what.events")}
          columns={columns}
          rowKey={eventKey}
          rows={page.events}
          loading={false}
          empty={<p>{t("adminTeams.none.events")}</p>}
          more={
            <LoadMore
              list={list}
              what="events"
              words={words}
              className="mt-3"
            />
          }
        />
      </ListArea>
    </Section>
  );
}

function TeamState({ team }: { team: AdminTeamSummary }) {
  const t = useT();
  if (team.state === "active")
    return (
      <StatusText tone="success">{t("adminTeams.view.active")}</StatusText>
    );
  return (
    <StatusText>
      <span>
        {t("adminTeams.view.deleted")} <ListedTime value={team.deleted_at} />
      </span>
    </StatusText>
  );
}

function TeamFacts({
  detail: { team, invitations },
}: {
  detail: AdminTeamDetail;
}) {
  const { locale, t } = useLocale();
  return (
    <Facts look="columns" label={t("adminTeams.summary")}>
      <Fact label={t("adminTeams.owner")}>
        <span
          className={`flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 ${NAME_TARGET}`}
        >
          <Person person={team.owner} withState={team.state !== "active"} />
          <OwnerStanding team={team} />
        </span>
      </Fact>
      <Fact label={t("adminTeams.created")}>
        <Time value={team.created_at} locale={locale} />
      </Fact>
      <Fact label={t("adminTeams.admins")}>
        <span className="tabular-nums">{team.admin_count}</span>
      </Fact>
      <Fact label={t("adminTeams.links")}>
        <span className="tabular-nums">
          {t("adminTeams.linkCounts", {
            open: invitations.open,
            used: invitations.claimed,
            expired: invitations.expired,
            withdrawn: invitations.revoked,
          })}
        </span>
      </Fact>
    </Facts>
  );
}

export default function AdminTeamPage() {
  const { teamId } = useParams<{ teamId: string }>();
  const t = useT();
  const words = useUsersListWords();
  const [denied, setDenied] = useState(false);
  const list = useCursorPages<TeamRead>({
    first: useAdminView(teamRead, teamId),
    next: async (before, last, signal) => {
      const older = await listAdminTeamAudit(teamId, before, signal);
      return { ...last, events: older.events, next_cursor: older.next_before };
    },
    merge: (previous, older) => ({
      ...older,
      events: [...previous.events, ...older.events],
    }),
    onDenied: useCallback(() => setDenied(true), []),
  });
  const { page, loading, reading, error, stale, retry, reload } = list;
  if (denied) return <AdminRequired />;
  const detail = page?.detail;
  const missing = detail === null;
  return (
    <AdminPage section="users" translated>
      <ListWordsProvider value={words}>
        <PageHeader
          back={
            <BackLink href="/admin/users/teams">
              {t("adminAccounts.view.teams")}
            </BackLink>
          }
          title={
            detail?.team.name ??
            t(missing ? "adminTeams.notFound" : "adminTeams.team")
          }
          actions={
            <RefreshButton
              label={t("adminAccounts.refresh")}
              busy={reading}
              onClick={reload}
            />
          }
        >
          <DetailLines
            // Its line is there before it is read, so that nothing moves for it.
            states={
              detail ? (
                <TeamState team={detail.team} />
              ) : missing ? null : (
                <>&nbsp;</>
              )
            }
            id={teamId}
          />
        </PageHeader>
        {detail && <OwnerNotice detail={detail} />}
        {stale && page && error !== null ? (
          <ListStale readAt={page.read_at} reason={error} onRetry={retry} />
        ) : (
          <ReadNotice translated error={error} onRetry={retry} />
        )}
        {missing && <EmptyState>{t("adminTeams.missing")}</EmptyState>}
        <Outlined
          name="admin:team"
          loading={loading}
          label={t("adminAccounts.list.loading", {
            what: t("adminTeams.what.team"),
          })}
          outline={<GroupOutline rows={6} />}
        >
          {page && detail && (
            <div className={DETAIL_COLUMN}>
              <TeamFacts detail={detail} />
              <Members detail={detail} />
              <JoinRequests detail={detail} />
              <History page={page} list={list} />
            </div>
          )}
        </Outlined>
      </ListWordsProvider>
    </AdminPage>
  );
}
