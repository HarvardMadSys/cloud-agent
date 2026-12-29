// How the team pages say that someone in a team can no longer use Agent: the account's own state,
// in place of the plain membership. A team whose owner cannot is flagged, since only the owner can
// appoint or remove administrators, transfer the team or delete it.
import Link from "next/link";
import { useT } from "@/components/providers/LocaleProvider";
import { Callout } from "@/components/ui/Callout";
import { StatusText } from "@/components/ui/StatusText";
import type {
  AccountStanding,
  AdminTeamDetail,
  AdminTeamSummary,
} from "@/lib/api/adminTeams";
import type { TranslationKey } from "@/lib/i18n/translate";

/** Around an account's name: 44px high under a finger, over the room that its row has around it. */
export const NAME_TARGET =
  "[@media(pointer:coarse)]:[&_a]:-my-3 [@media(pointer:coarse)]:[&_a]:py-3";

type Unusable = Exclude<AccountStanding, "active">;

const LABELS: Record<Unusable, TranslationKey> = {
  suspended: "adminAccounts.state.suspended",
  deleted: "adminAccounts.state.deleted",
  access_withdrawn: "adminTeams.standing.withdrawn",
  no_access: "adminTeams.standing.noAccess",
};

const OWNER_SENTENCES: Record<Unusable, TranslationKey> = {
  suspended: "adminTeams.owner.suspended",
  deleted: "adminTeams.owner.closed",
  access_withdrawn: "adminTeams.owner.withdrawn",
  no_access: "adminTeams.owner.noAccess",
};

/** Whether the standing keeps the account from acting in its team; one not read says nothing. */
export function cannotAct(
  standing: AccountStanding | null | undefined,
): standing is Unusable {
  return standing != null && standing !== "active";
}

/** The account's standing in words with a warning dot, or nothing while it may use Agent. */
export function Standing({
  standing,
  title,
}: {
  standing: AccountStanding | null | undefined;
  title?: string;
}) {
  const t = useT();
  if (!cannotAct(standing)) return null;
  return (
    <span title={title} className="inline-flex shrink-0 text-foreground">
      <StatusText tone="warning">{t(LABELS[standing])}</StatusText>
    </span>
  );
}

/** The owner's standing, for a team still active: a deleted team needs no owner. */
export function OwnerStanding({
  team,
  title,
}: {
  team: AdminTeamSummary;
  title?: string;
}) {
  if (team.state !== "active") return null;
  return <Standing standing={team.owner_standing} title={title} />;
}

/**
 * What a team's page says when its owner cannot use Agent: what only the owner can do, whether an
 * administrator of it can still run the team, and, for a closed owner, where the team is handed to
 * a member.
 */
export function OwnerNotice({
  detail: { team, members },
}: {
  detail: AdminTeamDetail;
}) {
  const t = useT();
  const standing = team.owner_standing;
  if (team.state !== "active" || !cannotAct(standing)) return null;
  // One whose account was not read may still run the team, so only those known to be unable to use
  // Agent count as unable.
  const adminMayAct = members.some(
    (member) =>
      member.state === "active" &&
      member.role === "admin" &&
      !cannotAct(member.standing),
  );
  return (
    <Callout className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 text-sm leading-6">
      <div className="min-w-0 flex-[1_1_20rem]">
        <p>
          <span className="font-semibold">{t(OWNER_SENTENCES[standing])}</span>{" "}
          {t("adminTeams.owner.only")}
        </p>
        {!adminMayAct && <p>{t("adminTeams.owner.nobody")}</p>}
        {standing === "deleted" && <p>{t("adminTeams.owner.handOver")}</p>}
      </div>
      <Link
        href={`/admin/users/${encodeURIComponent(team.owner.user_id)}`}
        className="ui-button ui-button-secondary shrink-0"
      >
        {t("adminTeams.owner.open")}
      </Link>
    </Callout>
  );
}
