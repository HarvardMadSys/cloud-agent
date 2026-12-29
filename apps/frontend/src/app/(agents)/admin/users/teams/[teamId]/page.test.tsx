// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";

vi.mock("@/lib/api/adminSettings", () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LocaleProvider } from "@/components/providers/LocaleProvider";
import { LOCALE_STORAGE_KEY } from "@/lib/i18n/locales";
import { loadDictionary } from "@/lib/i18n/translate";
import type { AccountEntry } from "@/lib/api/accounts";
import { lookupAccounts } from "@/lib/api/accountLookup";
import {
  getAdminTeam,
  listAdminTeamAudit,
  type AdminTeamAuditEvent,
  type AdminTeamDetail,
  type AdminTeamPerson,
} from "@/lib/api/adminTeams";
import { APIError } from "@/lib/utils/errors";

vi.mock("next/navigation", () => ({
  useParams: () => ({ teamId: "ateam_1" }),
}));
vi.mock("@/lib/api/adminTeams", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/adminTeams")>()),
  getAdminTeam: vi.fn(),
  listAdminTeamAudit: vi.fn(),
}));

import AdminTeamPage from "./page";

const AT = "2026-10-15T12:00:00Z";

function person(
  user_id: string,
  display_name = "",
  email: string | null = null,
): AdminTeamPerson {
  return {
    user_id,
    display_name,
    email,
    avatar_data_url: "data:image/svg+xml,<svg/>",
  };
}

function event(
  id: number,
  overrides: Partial<AdminTeamAuditEvent> = {},
): AdminTeamAuditEvent {
  return {
    id,
    action: "member_removed",
    actor: person("alice", "Alice"),
    target_user: person("carol", "", "carol@example.com"),
    target_id: null,
    created_at: AT,
    ...overrides,
  };
}

function detail(): AdminTeamDetail {
  return {
    team: {
      id: "ateam_1",
      name: "Platform",
      state: "active",
      owner: person("alice", "Alice", "alice@example.com"),
      owner_standing: "active",
      member_count: 2,
      admin_count: 1,
      pending_request_count: 1,
      created_at: AT,
      deleted_at: null,
    },
    members: [
      {
        ...person("alice", "Alice", "alice@example.com"),
        role: "owner",
        state: "active",
        standing: "active",
        joined_at: AT,
        departed_at: null,
      },
      {
        // As the server sends someone with no profile name: the email in its place.
        ...person("bob", "bob@example.com", "bob@example.com"),
        role: "admin",
        state: "active",
        standing: "active",
        joined_at: AT,
        departed_at: null,
      },
      {
        ...person("carol", "", null),
        role: "member",
        state: "removed",
        standing: null,
        joined_at: AT,
        departed_at: AT,
      },
    ],
    join_requests: [
      {
        ...person("dave", "Dave"),
        id: "atjr_1",
        state: "pending",
        created_at: AT,
        expires_at: AT,
      },
    ],
    invitations: { open: 1, expired: 2, claimed: 3, revoked: 0 },
    departed_member_count: 1,
  };
}

/** The account behind a person, as the account lookup returns it. */
function account(
  id: string,
  name: string | null,
  email: string | null = null,
): AccountEntry {
  return {
    id,
    email,
    status: "active",
    identity: {
      email,
      login_name: null,
      phone: null,
      user_name: name,
      label: email ?? id,
    },
  } as AccountEntry;
}

beforeEach(() => {
  vi.mocked(getAdminTeam).mockReset();
  vi.mocked(listAdminTeamAudit).mockReset();
  vi.mocked(lookupAccounts).mockResolvedValue({
    accounts: [
      account("alice", "Alice", "alice@example.com"),
      account("bob", null, "bob@example.com"),
      account("carol", null),
      account("dave", "Dave"),
    ],
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Admin → Teams → one team", () => {
  it("shows members past and present, waiting requests, links and history", async () => {
    vi.mocked(getAdminTeam).mockResolvedValue(detail());
    vi.mocked(listAdminTeamAudit)
      .mockResolvedValueOnce({
        events: [
          event(9),
          event(8, {
            action: "join_approved",
            target_user: person("bob", "", "bob@example.com"),
          }),
        ],
        next_before: 8,
      })
      .mockResolvedValueOnce({
        events: [
          event(7, { action: "environment_created", target_user: null }),
          event(6, { action: "team_created", target_user: null }),
        ],
        next_before: null,
      });

    render(<AdminTeamPage />);

    expect(await screen.findByText("Platform")).toBeInTheDocument();
    const members = screen.getByRole("region", { name: "Members (2)" });
    const rows = within(members).getAllByRole("row").slice(1);
    expect(
      rows.map((row) => within(row).getAllByRole("cell")[0].textContent),
    ).toEqual(["Owner", "Admin", "Member"]);
    expect(within(rows[2]).getByText(/^Removed/)).toBeInTheDocument();
    // Every departure is listed, so none is counted.
    expect(members).not.toHaveTextContent(/Showing the latest/);
    expect(
      screen.getByRole("region", { name: "Waiting to join (1)" }),
    ).toHaveTextContent("Dave");
    expect(
      screen.getByText("1 open, 3 used, 2 expired, 0 withdrawn"),
    ).toBeInTheDocument();
    expect(
      within(members).getByRole("link", { name: "Show in People" }),
    ).toHaveAttribute("href", "/admin/users?team=ateam_1");
    // Each person is named as every admin page names an account, linking to its
    // page: bob, with no profile name, by his email; carol, with neither, as
    // Unnamed user and her id.
    expect(
      await within(rows[0]).findByRole("link", {
        name: "Alice alice@example.com",
      }),
    ).toHaveAttribute("href", "/admin/users/alice");
    expect(
      within(rows[1]).getByRole("link", { name: "bob@example.com" }),
    ).toHaveAttribute("href", "/admin/users/bob");
    expect(
      within(rows[2]).getByRole("link", { name: "Unnamed user carol" }),
    ).toHaveAttribute("href", "/admin/users/carol");
    const summary = document.querySelector<HTMLElement>("dl")!;
    expect(
      within(summary).getByRole("link", { name: "Alice alice@example.com" }),
    ).toHaveAttribute("href", "/admin/users/alice");
    const waiting = screen.getByRole("region", { name: "Waiting to join (1)" });
    expect(within(waiting).getByRole("link", { name: "Dave" })).toHaveAttribute(
      "href",
      "/admin/users/dave",
    );

    const history = screen.getByRole("region", { name: "History" });
    expect(history).toHaveTextContent("Removed carol@example.com");
    expect(history).toHaveTextContent(
      "Approved bob@example.com’s request to join",
    );
    fireEvent.click(
      within(history).getByRole("button", { name: "Show more changes" }),
    );
    await waitFor(() => expect(history).toHaveTextContent("Created the team"));
    expect(history).toHaveTextContent("Created a team environment");
    expect(listAdminTeamAudit).toHaveBeenLastCalledWith(
      "ateam_1",
      8,
      expect.any(AbortSignal),
    );
    expect(
      within(history).queryByRole("button", { name: "Show more changes" }),
    ).not.toBeInTheDocument();
  });

  it("reads the events that failed again on Retry, and keeps those already read", async () => {
    vi.mocked(getAdminTeam).mockResolvedValue(detail());
    vi.mocked(listAdminTeamAudit)
      .mockResolvedValueOnce({ events: [event(9)], next_before: 9 })
      .mockResolvedValueOnce({
        events: [
          event(8, { action: "environment_created", target_user: null }),
        ],
        next_before: 8,
      })
      .mockRejectedValueOnce(new Error("Service unavailable"))
      .mockResolvedValueOnce({
        events: [event(7, { action: "team_created", target_user: null })],
        next_before: null,
      });
    render(<AdminTeamPage />);
    const history = await screen.findByRole("region", { name: "History" });
    const press = (name: string) =>
      fireEvent.click(within(history).getByRole("button", { name }));
    press("Show more changes");
    await waitFor(() =>
      expect(history).toHaveTextContent("Created a team environment"),
    );
    press("Show more changes");
    expect(await within(history).findByRole("alert")).toHaveTextContent(
      "Service unavailable",
    );

    press("Try again");
    await waitFor(() => expect(history).toHaveTextContent("Created the team"));
    expect(listAdminTeamAudit).toHaveBeenLastCalledWith(
      "ateam_1",
      8,
      expect.any(AbortSignal),
    );
    expect(history).toHaveTextContent("Created a team environment");
    expect(getAdminTeam).toHaveBeenCalledTimes(1);
  });

  it("says how many departures it lists of all the team has had", async () => {
    vi.mocked(getAdminTeam).mockResolvedValue({
      ...detail(),
      departed_member_count: 120,
    });
    vi.mocked(listAdminTeamAudit).mockResolvedValue({
      events: [],
      next_before: null,
    });

    render(<AdminTeamPage />);

    const members = await screen.findByRole("region", { name: "Members (2)" });
    expect(members).toHaveTextContent(
      "Showing the latest 1 of 120 people who left or were removed.",
    );
  });

  it("counts every request waiting, not only the oldest ones it lists", async () => {
    const team = detail();
    // The list holds the oldest 50 requests; the count is all of them.
    vi.mocked(getAdminTeam).mockResolvedValue({
      ...team,
      team: { ...team.team, pending_request_count: 60 },
    });
    vi.mocked(listAdminTeamAudit).mockResolvedValue({
      events: [],
      next_before: null,
    });

    render(<AdminTeamPage />);

    const requests = await screen.findByRole("region", {
      name: "Waiting to join (60)",
    });
    expect(requests).toHaveTextContent("Dave");
    expect(requests).toHaveTextContent("Showing the oldest 1 of 60.");
  });

  it("says when the owner cannot use Agent, and shows why in place of the membership", async () => {
    const team = detail();
    const [owner, admin, departed] = team.members;
    vi.mocked(getAdminTeam).mockResolvedValue({
      ...team,
      team: { ...team.team, owner_standing: "suspended" },
      members: [
        { ...owner, standing: "suspended" },
        { ...admin, standing: "access_withdrawn" },
        departed,
      ],
    });
    vi.mocked(listAdminTeamAudit).mockResolvedValue({
      events: [],
      next_before: null,
    });

    render(<AdminTeamPage />);

    expect(
      (await screen.findByText("The owner’s account is suspended.")).closest(
        "p",
      ),
    ).toHaveTextContent(
      "The owner’s account is suspended. Only the owner can appoint or remove admins, transfer ownership or delete the team.",
    );
    // Its one admin cannot use Agent either.
    expect(
      screen.getByText(
        /^No team admin can use Agent either, so nobody can manage/,
      ),
    ).toBeInTheDocument();
    const rows = within(screen.getByRole("region", { name: "Members (2)" }))
      .getAllByRole("row")
      .slice(1);
    expect(
      rows.map((row) => within(row).getAllByRole("cell")[1].textContent),
    ).toEqual([
      "Suspended",
      "Access withdrawn",
      expect.stringMatching(/^Removed /),
    ]);
    expect(document.querySelector("dl")).toHaveTextContent("Suspended");
    // Only a closed owner's account offers the hand-over.
    expect(
      screen.getByRole("link", { name: "Open the owner’s account" }),
    ).toHaveAttribute("href", "/admin/users/alice");
    expect(
      screen.queryByText(/^Hand the team to one of its members/),
    ).toBeNull();
  });

  it("sends an administrator to a closed owner’s account to hand the team over", async () => {
    const team = detail();
    vi.mocked(getAdminTeam).mockResolvedValue({
      ...team,
      team: { ...team.team, owner_standing: "deleted" },
      members: team.members.map((member) =>
        member.role === "owner" ? { ...member, standing: "deleted" } : member,
      ),
    });
    vi.mocked(listAdminTeamAudit).mockResolvedValue({
      events: [],
      next_before: null,
    });

    render(<AdminTeamPage />);

    expect(
      await screen.findByRole("link", { name: "Open the owner’s account" }),
    ).toHaveAttribute("href", "/admin/users/alice");
    expect(
      screen.getByText(/^The owner’s account is closed\./),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/^Hand the team to one of its members/),
    ).toBeInTheDocument();
    // The owner's row says Closed, as People does.
    expect(screen.getAllByText("Closed").length).toBeGreaterThan(0);
    // bob is an admin who can still run the team.
    expect(screen.queryByText(/^No team admin can use Agent/)).toBeNull();
  });

  it("does not say no admin can use Agent while an admin’s account was not read", async () => {
    const team = detail();
    const [owner, admin, departed] = team.members;
    vi.mocked(getAdminTeam).mockResolvedValue({
      ...team,
      team: {
        ...team.team,
        owner_standing: "suspended",
        member_count: 3,
        admin_count: 2,
      },
      members: [
        { ...owner, standing: "suspended" },
        // The server could not read bob's account: he may still run the team.
        { ...admin, standing: null },
        {
          ...person("erin", "Erin", "erin@example.com"),
          role: "admin",
          state: "active",
          standing: "suspended",
          joined_at: AT,
          departed_at: null,
        },
        departed,
      ],
    });
    vi.mocked(listAdminTeamAudit).mockResolvedValue({
      events: [],
      next_before: null,
    });

    render(<AdminTeamPage />);

    expect(
      await screen.findByText("The owner’s account is suspended."),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^No team admin can use Agent/)).toBeNull();
  });

  it("says nothing about an owner who may use Agent, or whose account was not read", async () => {
    const team = detail();
    vi.mocked(getAdminTeam).mockResolvedValue({
      ...team,
      team: { ...team.team, owner_standing: null },
    });
    vi.mocked(listAdminTeamAudit).mockResolvedValue({
      events: [],
      next_before: null,
    });

    render(<AdminTeamPage />);

    await screen.findByRole("region", { name: "Members (2)" });
    expect(screen.queryByText(/^The owner/)).toBeNull();
    for (const label of [
      "Suspended",
      "Closed",
      "Access withdrawn",
      "No Agent access",
    ])
      expect(screen.queryByText(label)).toBeNull();
  });

  it("keeps what it shows when Refresh fails, and says from when it is", async () => {
    vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 11, 20, 9, 12) });
    vi.mocked(getAdminTeam).mockResolvedValue(detail());
    vi.mocked(listAdminTeamAudit).mockResolvedValue({
      events: [event(9)],
      next_before: null,
    });
    render(<AdminTeamPage />);
    await screen.findByRole("region", { name: "Members (2)" });
    vi.setSystemTime(new Date(2026, 11, 20, 9, 30));
    vi.mocked(getAdminTeam).mockRejectedValueOnce(new Error("Out of reach"));
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(
      await screen.findByText("Could not refresh. Showing 09:12."),
    ).toBeInTheDocument();
    expect(screen.getByText("Out of reach")).toBeInTheDocument();
    expect(
      screen.getByRole("region", { name: "Members (2)" }),
    ).toBeInTheDocument();
  });

  it("says when a deleted team went, and offers none of its people in People", async () => {
    const team = detail();
    vi.mocked(getAdminTeam).mockResolvedValue({
      ...team,
      team: {
        ...team.team,
        state: "deleted",
        deleted_at: AT,
        owner_standing: "deleted",
      },
    });
    vi.mocked(listAdminTeamAudit).mockResolvedValue({
      events: [],
      next_before: null,
    });
    render(<AdminTeamPage />);
    expect(await screen.findByText(/^Deleted/)).toHaveTextContent(
      /^Deleted 15 Oct/,
    );
    expect(screen.queryByRole("link", { name: "Show in People" })).toBeNull();
    expect(screen.queryByText(/^The owner/)).toBeNull();
  });

  it("is in the administrator’s language", async () => {
    await loadDictionary("zh-CN");
    localStorage.setItem(LOCALE_STORAGE_KEY, "zh-CN");
    vi.mocked(getAdminTeam).mockResolvedValue(detail());
    vi.mocked(listAdminTeamAudit).mockResolvedValue({
      events: [event(9)],
      next_before: null,
    });
    render(
      <LocaleProvider>
        <AdminTeamPage />
      </LocaleProvider>,
    );
    expect(
      await screen.findByText("移除了 carol@example.com"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("region", { name: "成员（2）" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/^1 个有效，3 个已使用/)).toBeInTheDocument();
    localStorage.clear();
  });

  it("says when there is no such team", async () => {
    vi.mocked(getAdminTeam).mockRejectedValue(
      new APIError("not_found", "No such team.", 404),
    );
    vi.mocked(listAdminTeamAudit).mockRejectedValue(
      new APIError("not_found", "No such team.", 404),
    );

    render(<AdminTeamPage />);

    expect(
      await screen.findByText("There is no team with this ID."),
    ).toBeInTheDocument();
  });
});
