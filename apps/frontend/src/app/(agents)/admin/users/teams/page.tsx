"use client";
// Admin → Users → Teams: every team on the platform, newest first, deleted ones included. Owners
// and admins manage their teams from Settings, so nothing is changed here. The search and the state
// shown stay in the address, so Back from a team, a reload or a link keeps them.
import Link from "next/link";
import { Suspense, useCallback, useMemo, useState } from "react";
import {
  ListArea,
  ListHead,
  ListStale,
} from "@/components/features/admin/list/ListHead";
import {
  ListTable,
  RowLine,
  RowName,
  type ListColumn,
} from "@/components/features/admin/list/ListTable";
import { ListToolbar } from "@/components/features/admin/list/ListToolbar";
import { PHONE_LINE } from "@/components/features/admin/list/listFolds";
import { ListWordsProvider } from "@/components/features/admin/list/listWords";
import { useT } from "@/components/providers/LocaleProvider";
import { StatusText } from "@/components/ui/StatusText";
import {
  listAdminTeams,
  personName,
  type AdminTeamStateFilter,
  type AdminTeamSummary,
} from "@/lib/api/adminTeams";
import type { TranslationKey, Translator } from "@/lib/i18n/translate";
import { AccountName } from "../../accountNames";
import { AdminPage } from "../../AdminPage";
import { useAdminView } from "../../adminKept";
import { LoadMore } from "../../CursorList";
import { teams as teamsRead } from "../../reads/teams";
import { AdminRequired } from "../../shared";
import { useCursorPages } from "../../useCursorPages";
import { useQueryFilters } from "../../useQueryFilters";
import { ListedTime } from "../ListedTime";
import { useMoreWords, useUsersListWords } from "../listWords";
import { useUsersTabs } from "../UsersTabs";
import { NAME_TARGET, OwnerStanding } from "./standing";

/** Each view, what its rows are called and what it says when it has none. */
const STATES: {
  value: AdminTeamStateFilter;
  label: TranslationKey;
  what: TranslationKey;
  none: TranslationKey;
}[] = [
  {
    value: "active",
    label: "adminTeams.view.active",
    what: "adminTeams.what.active",
    none: "adminTeams.none.active",
  },
  {
    value: "deleted",
    label: "adminTeams.view.deleted",
    what: "adminTeams.what.deleted",
    none: "adminTeams.none.deleted",
  },
  {
    value: "all",
    label: "adminTeams.view.all",
    what: "adminTeams.what.all",
    none: "adminTeams.none.all",
  },
];

interface TeamFilters {
  q: string;
  state: AdminTeamStateFilter;
}

/** What a query asks for; a state the page does not offer reads as Active. */
function filtersFromQuery(query: string): TeamFilters {
  const params = new URLSearchParams(query);
  const state =
    STATES.find((item) => item.value === params.get("state"))?.value ??
    "active";
  return { q: (params.get("q") ?? "").trim().slice(0, 256), state };
}

/** The query for these filters, leaving out the defaults. */
function queryFromFilters({ q, state }: TeamFilters): string {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (state !== "active") params.set("state", state);
  return params.toString();
}

/** A team's owner. One who cannot use Agent, of a team still active, says why beside the name. */
function Owner({ team }: { team: AdminTeamSummary }) {
  const t = useT();
  const { owner } = team;
  return (
    <span
      className={`flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 ${NAME_TARGET}`}
    >
      <AccountName
        id={owner.user_id}
        recorded={personName(owner) ?? owner.email}
        withState={team.state !== "active"}
        localized
      />
      <OwnerStanding team={team} title={t("adminTeams.owner.hint")} />
    </span>
  );
}

/** Its number of members, which opens them in People. */
function MemberCount({
  team: { id, name, member_count: count },
}: {
  team: AdminTeamSummary;
}) {
  const t = useT();
  return (
    <Link
      href={`/admin/users?team=${encodeURIComponent(id)}`}
      aria-label={t(
        count === 1 ? "adminAccounts.membersOfOne" : "adminAccounts.membersOf",
        {
          count,
          team: name,
        },
      )}
      className="ui-focus-ring rounded text-foreground hover:underline [@media(pointer:coarse)]:-m-3 [@media(pointer:coarse)]:p-3"
    >
      {count}
    </Link>
  );
}

const Count = ({ value }: { value: number }) => (
  <span className={value ? undefined : "text-muted"}>{value}</span>
);

const keyOf = (team: AdminTeamSummary) => team.id;

function columnsOf(t: Translator): ListColumn<AdminTeamSummary>[] {
  return [
    {
      key: "team",
      label: t("adminTeams.team"),
      cell: (team) => (
        <>
          <span className="flex flex-wrap items-baseline gap-x-3">
            <RowName href={`/admin/users/teams/${encodeURIComponent(team.id)}`}>
              {team.name}
            </RowName>
            {team.state === "deleted" && (
              <StatusText>{t("adminTeams.view.deleted")}</StatusText>
            )}
          </span>
          <span className={`mt-1 [@media(pointer:coarse)]:mt-6 ${PHONE_LINE}`}>
            <Owner team={team} />
          </span>
          {team.pending_request_count > 0 && (
            <span className={`mt-1 text-xs text-secondary ${PHONE_LINE}`}>
              {t("adminTeams.waitingCount", {
                count: team.pending_request_count,
              })}
            </span>
          )}
          <RowLine className="hidden tabular-nums list-narrow:block">
            {t("adminTeams.admins")} {team.admin_count}
            <span className="hidden list-phone:inline">
              {" · "}
              {t("adminTeams.created")} <ListedTime value={team.created_at} />
            </span>
          </RowLine>
        </>
      ),
      bones: ["w-28"],
    },
    {
      key: "owner",
      label: t("adminTeams.owner"),
      folds: "phone",
      width: "w-[34%]",
      cell: (team) => <Owner team={team} />,
      bones: ["w-36"],
    },
    {
      key: "members",
      label: t("adminTeams.members"),
      end: true,
      width: "w-[10%] list-narrow:w-[14%] list-phone:w-20",
      cell: (team) => <MemberCount team={team} />,
      bones: ["w-4"],
    },
    {
      key: "admins",
      label: t("adminTeams.admins"),
      folds: "narrow",
      end: true,
      width: "w-[10%]",
      cell: (team) => <Count value={team.admin_count} />,
      bones: ["w-4"],
    },
    {
      key: "waiting",
      label: t("adminTeams.waiting"),
      folds: "phone",
      end: true,
      width: "w-[12%] list-narrow:w-[16%]",
      cell: (team) => <Count value={team.pending_request_count} />,
      bones: ["w-4"],
    },
    {
      key: "created",
      label: t("adminTeams.created"),
      folds: "phone",
      end: true,
      width: "w-[15%] list-narrow:w-[19%]",
      cell: (team) => (
        <span className="text-muted">
          <ListedTime value={team.created_at} />
        </span>
      ),
      bones: ["w-24"],
    },
  ];
}

function Teams() {
  const t = useT();
  const words = useUsersListWords();
  const tabs = useUsersTabs("teams");
  const [{ q, state }, setFilters] = useQueryFilters(
    filtersFromQuery,
    queryFromFilters,
  );
  const [denied, setDenied] = useState(false);
  const list = useCursorPages({
    first: useAdminView(teamsRead, q, state),
    next: async (before, last, signal) => {
      const next = await listAdminTeams({ q, state, before }, signal);
      return { ...last, teams: next.teams, next_cursor: next.next_before };
    },
    merge: (previous, next) => ({
      ...next,
      teams: [...previous.teams, ...next.teams],
    }),
    onDenied: useCallback(() => setDenied(true), []),
  });
  const { page, reading, error, stale, retry, reload } = list;
  const columns = useMemo(() => columnsOf(t), [t]);
  const view = STATES.find(({ value }) => value === state) ?? STATES[0];
  const more = useMoreWords(t(view.what));
  if (denied) return <AdminRequired />;
  return (
    <AdminPage section="users" translated>
      <ListWordsProvider value={words}>
        <ListHead title={t("adminAccounts.section")} tabs={tabs} />
        <ListArea>
          <ListToolbar
            search={{
              value: q,
              onChange: (value) =>
                setFilters((current) => ({ ...current, q: value.trim() })),
              label: t("adminTeams.search"),
              placeholder: t("adminTeams.searchIn"),
              maxLength: 256,
            }}
            views={{
              items: STATES.map(({ value, label }) => ({
                value,
                label: t(label),
              })),
              current: state,
              onChange: (next) =>
                setFilters((current) => ({ ...current, state: next })),
            }}
            onRefresh={reload}
            refreshing={reading}
          />
          {stale && page && error !== null && (
            <ListStale readAt={page.read_at} reason={error} onRetry={retry} />
          )}
          <ListTable
            name="admin:teams"
            label={t("adminAccounts.view.teams")}
            what={t(view.what)}
            columns={columns}
            rowKey={keyOf}
            rows={page?.teams ?? null}
            loading={reading}
            error={error}
            onRetry={retry}
            filtered={q !== ""}
            onClearFilters={() =>
              setFilters((current) => ({ ...current, q: "" }))
            }
            empty={<p>{t(view.none)}</p>}
            more={
              <LoadMore
                list={list}
                what="teams"
                words={more}
                className="mt-3"
              />
            }
          />
        </ListArea>
      </ListWordsProvider>
    </AdminPage>
  );
}

export default function AdminTeamsPage() {
  return (
    <Suspense fallback={null}>
      <Teams />
    </Suspense>
  );
}
