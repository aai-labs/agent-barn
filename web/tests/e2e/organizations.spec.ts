import { expect, test } from "@playwright/test";

import { OrganizationDetailPage } from "../pages/organization-detail-page.po";
import { DataSupport } from "../pages/data-support/data-support.po";
import { ORG_A_ID, ORG_B_ID } from "../pages/data-support/organization-data-support.po";
import { scrollPage } from "../support/page-scroll";

const ORGS_URL = "/dashboard/platform/organizations";
const DETAIL_URL = `/dashboard/${ORG_A_ID}/members`;

function twoOrgs() {
  return [
    {
      id: ORG_A_ID,
      created_at: "2024-01-01T00:00:00Z",
      updated_at: "2024-01-01T00:00:00Z",
      name: "AAI Labs",
      description: "Starter organization",
      is_default: false,
      owner_email: "owner@example.com",
      owner_name: "Grace Hopper",
    },
    {
      id: ORG_B_ID,
      created_at: "2024-01-01T00:00:00Z",
      updated_at: "2024-01-01T00:00:00Z",
      name: "Globex",
      description: "Second organization",
      is_default: false,
      owner_email: "hank@globex.com",
      owner_name: "Hank Scorpio",
    },
  ];
}

function platformOrganization(index: number) {
  return {
    id: `22222222-2222-4222-8222-${String(index).padStart(12, "0")}`,
    created_at: "2024-01-01T00:00:00Z",
    updated_at: "2024-01-01T00:00:00Z",
    name: `Organization ${index}`,
    description: "Test organization",
    owner_email: `owner-${index}@example.com`,
    owner_name: `Owner ${index}`,
  };
}

function userWithOrgMemberships({
  isPlatformAdmin = true,
  roles = ["OWNER", "OWNER"],
}: {
  isPlatformAdmin?: boolean;
  roles?: [string, string] | string[];
} = {}) {
  const [orgA, orgB] = twoOrgs();
  const userId = "44444444-4444-4444-8444-444444444444";
  const membership = (organization: unknown, role: string, id: string) => ({
    id,
    created_at: "2024-01-01T00:00:00Z",
    updated_at: "2024-01-01T00:00:00Z",
    user_id: userId,
    organization_id: (organization as { id: string }).id,
    role,
    organization,
  });
  return {
    id: userId,
    created_at: "2024-01-01T00:00:00Z",
    updated_at: "2024-01-01T00:00:00Z",
    full_name: "Grace Hopper",
    email: "owner-a@example.com",
    is_platform_admin: isPlatformAdmin,
    email_verified_at: "2024-01-01T00:00:00Z",
    organization_users: [
      membership(orgA, roles[0] ?? "OWNER", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
      membership(orgB, roles[1] ?? "OWNER", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
    ],
  };
}

// Organization creation is self-service only, via the org switcher inside
// Organization View (see "Organization creation for ordinary users" below) —
// the Platform View grid at ORGS_URL has no create action of its own.
test.describe("Organizations — list", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.organizations.interceptListOrganizations();
  });

  test("renders the organizations list", async ({ page }) => {
    await page.goto(ORGS_URL);
    await expect(page.getByRole("heading", { name: /organizations/i })).toBeVisible();
    await expect(page.getByText("AAI Labs").first()).toBeVisible();
  });

  test("loads more organizations when the grid reaches its loading sentinel", async ({ page }) => {
    const firstPage = Array.from({ length: 20 }, (_, index) => platformOrganization(index));
    await data.organizations.interceptListOrganizations({ pages: [firstPage, [platformOrganization(20)]] });

    await page.goto(ORGS_URL);
    await expect(page.getByText("Organization 0")).toBeVisible();

    await scrollPage(page, "bottom");

    await expect(page.getByText("Organization 20")).toBeVisible();
  });
});

test.describe("Platform organization detail", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.organizations.interceptGetPlatformOrganization();
    await data.organizations.interceptGetPlatformOrganizationMembers();
  });

  test("renders allowlisted organization identity and members", async ({ page }) => {
    await page.goto(`/dashboard/platform/organizations/${ORG_A_ID}`);

    await expect(page.getByRole("heading", { name: "AAI Labs" })).toBeVisible();
    await expect(page.getByText("Starter organization")).toBeVisible();
    await expect(page.getByText("Grace Hopper").first()).toBeVisible();
    await expect(page.getByText("Ada Lovelace")).toBeVisible();
    await expect(page.getByRole("main").getByRole("link", { name: /organizations/i })).toHaveAttribute(
      "href",
      ORGS_URL,
    );
  });

  test("shows a retryable error for an unavailable organization", async ({ page }) => {
    await data.organizations.interceptGetPlatformOrganization({ status: 500 });
    await page.goto(`/dashboard/platform/organizations/${ORG_A_ID}`);

    await expect(page.getByText(/couldn't load this organization/i)).toBeVisible();
    await expect(page.getByRole("button", { name: /retry/i })).toBeVisible();
  });
});

test.describe("Organization creation for ordinary users", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest({
      userContext: userWithOrgMemberships({ isPlatformAdmin: false }),
    });
    await data.organizations.interceptCreateOrganization();
    await data.agents.interceptGetAgentsRequest();
  });

  test("organization switcher exposes self-service creation", async ({ page }) => {
    await page.goto(`/dashboard/${ORG_A_ID}`);
    await page.getByRole("button", { name: /^Switch organization/ }).click();
    await page.getByRole("menuitem", { name: /create organization/i }).click();
    await expect(page.getByRole("heading", { name: /^create organization$/i })).toBeVisible();

    await page.getByLabel("Name", { exact: true }).fill("Member Created Org");
    await expect(page.getByLabel(/owner email/i)).not.toBeVisible();
    await page.getByRole("button", { name: /^create$/i }).click();

    await expect(page.getByText(/Member Created Org created. You are its owner/i)).toBeVisible();
    await expect(page.getByRole("dialog")).not.toBeVisible();
  });

  test("shows the per-user creation limit conflict", async ({ page }) => {
    await data.organizations.interceptCreateOrganization({
      success: false,
      status: 409,
      detail: "You can create up to 5 organizations",
    });
    await page.goto(`/dashboard/${ORG_A_ID}`);
    await page.getByRole("button", { name: /^Switch organization/ }).click();
    await page.getByRole("menuitem", { name: /create organization/i }).click();
    await page.getByLabel("Name", { exact: true }).fill("Sixth Org");
    await page.getByRole("button", { name: /^create$/i }).click();

    await expect(page.getByText(/up to 5 organizations/i)).toBeVisible();
  });
});

test.describe("Organization detail — delete", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.organizations.interceptListOrganizations();
    await data.organizations.interceptGetOrganization();
    await data.organizations.interceptDeleteOrganization();
    await data.organizations.interceptGetMembers();
  });

  test("shows org details and members", async ({ page }) => {
    await page.goto(DETAIL_URL);
    await expect(page.getByRole("heading", { name: "AAI Labs" })).toBeVisible();
    await expect(page.getByText("Starter organization")).toBeVisible();
    await expect(page.getByText("ada@example.com")).toBeVisible();
  });

  test("delete requires typing the org name, then confirms", async ({ page }) => {
    await page.goto(DETAIL_URL);

    await page.getByRole("button", { name: /delete organization/i }).click();

    const dialog = page.getByRole("dialog");
    const confirm = dialog.getByRole("button", {
      name: /delete organization/i,
    });
    await expect(confirm).toBeDisabled();

    await dialog.getByLabel(/confirm organization name/i).fill("AAI Labs");
    await expect(confirm).toBeEnabled();
    await confirm.click();

    await expect(page.getByText(/organization deleted/i)).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`${ORGS_URL}$`));
  });

  test("drops the deleted organization from the switcher without a reload", async ({ page }) => {
    // The switcher lists the user's memberships from current-user-context, not from
    // the organizations queries, so it only refreshes if the delete invalidates that
    // too. Serve both orgs until the delete lands, then only Globex.
    let deleted = false;
    await page.route("**/api/v1/auth/me", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const context = userWithOrgMemberships();
      if (deleted) {
        context.organization_users = context.organization_users.filter(
          (membership) => membership.organization_id !== ORG_A_ID,
        );
      }
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(context),
      });
    });
    await page.route(`**/api/v1/organizations/${ORG_A_ID}`, async (route) => {
      if (route.request().method() !== "DELETE") {
        await route.fallback();
        return;
      }
      deleted = true;
      await route.fulfill({ status: 204, body: "" });
    });

    await page.goto(DETAIL_URL);

    const switcher = page.getByRole("button", { name: /^Switch organization/ });
    await switcher.click();
    await expect(page.getByRole("menuitem", { name: /aai labs/i })).toBeVisible();
    await page.keyboard.press("Escape");

    await page.getByRole("button", { name: /delete organization/i }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel(/confirm organization name/i).fill("AAI Labs");
    await dialog.getByRole("button", { name: /delete organization/i }).click();

    await expect(page.getByText(/organization deleted/i)).toBeVisible();

    await switcher.click();
    const switcherMenu = page.getByRole("menu");
    await expect(switcherMenu.getByRole("menuitem", { name: /globex/i })).toBeVisible();
    await expect(switcherMenu.getByRole("menuitem", { name: /aai labs/i })).toHaveCount(0);
  });

  test("takes an Owner who deletes their Organization to one they still belong to", async ({ page }) => {
    // Not a Platform admin, so the delete lands on "/", which picks an Organization from
    // the account. It must be the account as it is after the delete, not the cached one.
    let deleted = false;
    await page.route("**/api/v1/auth/me", async (route) => {
      if (route.request().method() !== "GET") {
        await route.fallback();
        return;
      }
      const context = userWithOrgMemberships({ isPlatformAdmin: false });
      if (deleted) {
        context.organization_users = context.organization_users.filter(
          (membership) => membership.organization_id !== ORG_A_ID,
        );
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(context) });
    });
    await page.route(`**/api/v1/organizations/${ORG_A_ID}`, async (route) => {
      if (route.request().method() !== "DELETE") {
        await route.fallback();
        return;
      }
      deleted = true;
      await route.fulfill({ status: 204, body: "" });
    });
    await data.agents.interceptGetAgentsRequest();
    // Every address the page is at after the delete; in-page navigations count too.
    const visited: string[] = [];
    page.on("framenavigated", (frame) => {
      if (deleted && frame === page.mainFrame()) visited.push(new URL(frame.url()).pathname);
    });

    await page.goto(DETAIL_URL);
    await page.getByRole("button", { name: /delete organization/i }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel(/confirm organization name/i).fill("AAI Labs");
    await dialog.getByRole("button", { name: /delete organization/i }).click();

    await expect(page.getByText(/organization deleted/i)).toBeVisible();
    await expect(page).toHaveURL(new RegExp(`/dashboard/${ORG_B_ID}(/|$)`));
    // Never back to the deleted Organization's dashboard on the way.
    expect(visited.filter((path) => path === `/dashboard/${ORG_A_ID}`)).toEqual([]);
  });
});

test.describe("Organization detail — members", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.organizations.interceptListOrganizations();
    await data.organizations.interceptGetOrganization();
    await data.organizations.interceptGetMembers();
    await data.organizations.interceptAddMember();
    await data.organizations.interceptChangeMemberRole();
    await data.organizations.interceptRemoveMember();
  });

  test("adds a member, who is emailed the invitation rather than shown a link", async ({ page }) => {
    await page.goto(DETAIL_URL);

    await page.getByRole("button", { name: /add member/i }).click();
    await page.getByLabel(/email/i).fill("teammate@example.com");
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /add member/i })
      .click();

    await expect(page.getByRole("heading", { name: /member invited/i })).toBeVisible();
    await expect(page.getByText(/get an email with a link to set their password/i)).toBeVisible();
    await expect(page.getByRole("dialog").locator("input[readonly]")).toHaveCount(0);
  });

  test("resending an invitation emails it and shows no link", async ({ page }) => {
    await data.organizations.interceptGetMembers({
      members: [
        {
          user_id: "77777777-7777-4777-8777-777777777777",
          email: "still-pending@example.com",
          full_name: null,
          role: "MEMBER",
          is_pending: true,
        },
      ],
    });
    const resent: string[] = [];
    await page.route("**/api/v1/organizations/*/members/*/resend-invite", (route) => {
      resent.push(route.request().method());
      return route.fulfill({ json: { invite_link: null } });
    });
    await page.goto(DETAIL_URL);

    await page.getByRole("button", { name: "Member actions" }).first().click();
    await page.getByRole("button", { name: /resend invite/i }).click();

    await expect(page.getByText("Invitation emailed to still-pending@example.com.")).toBeVisible();
    await expect(page.locator("input[readonly]")).toHaveCount(0);
    expect(resent).toEqual(["POST"]);
  });

  test("adding an existing active user reports no invite was sent", async ({ page }) => {
    // AF-244: an existing account keeps the one link it already has, so the add returns
    // no invite_link and the dialog must not claim one went out.
    await data.organizations.interceptAddMember({
      result: {
        member: {
          user_id: "66666666-6666-4666-8666-666666666666",
          email: "teammate@example.com",
          full_name: null,
          role: "MEMBER",
          is_pending: false,
        },
        invite_link: null,
      },
    });
    await page.goto(DETAIL_URL);

    await page.getByRole("button", { name: /add member/i }).click();
    await page.getByLabel(/email/i).fill("teammate@example.com");
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /add member/i })
      .click();

    await expect(page.getByRole("heading", { name: /member added/i })).toBeVisible();
    await expect(page.getByText(/can sign in right away/i)).toBeVisible();
    await expect(page.getByRole("dialog").locator("input[readonly]")).toHaveCount(0);
  });

  test("adding an existing pending user points the admin to Resend invite", async ({ page }) => {
    // AF-244 review: a pending user (never set a password) also gets no link, but the
    // copy must say so distinctly from an active user — they can't sign in yet, and the
    // admin needs the hint that Resend invite exists for them.
    await data.organizations.interceptAddMember({
      result: {
        member: {
          user_id: "77777777-7777-4777-8777-777777777777",
          email: "still-pending@example.com",
          full_name: null,
          role: "MEMBER",
          is_pending: true,
        },
        invite_link: null,
      },
    });
    await page.goto(DETAIL_URL);

    await page.getByRole("button", { name: /add member/i }).click();
    await page.getByLabel(/email/i).fill("still-pending@example.com");
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /add member/i })
      .click();

    await expect(page.getByRole("heading", { name: /member invited/i })).toBeVisible();
    await expect(page.getByText(/earlier invitation still works/i)).toBeVisible();
    await expect(page.getByText(/resend invite/i)).toBeVisible();
    await expect(page.getByRole("dialog").locator("input[readonly]")).toHaveCount(0);
  });

  test("promotes a member to admin via the actions menu", async ({ page }) => {
    await page.goto(DETAIL_URL);

    await page.getByRole("button", { name: /member actions/i }).click();
    await page.getByRole("button", { name: /make admin/i }).click();

    // Confirm in the dialog before the change is applied.
    await page
      .getByRole("dialog")
      .getByRole("button", { name: /make admin/i })
      .click();

    await expect(page.getByText(/is now admin/i)).toBeVisible();
  });

  test("removes a member after confirmation", async ({ page }) => {
    await page.goto(DETAIL_URL);

    await page.getByRole("button", { name: /member actions/i }).click();
    await page.getByRole("button", { name: /remove from org/i }).click();

    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText(/remove member/i)).toBeVisible();
    await dialog.getByRole("button", { name: /^remove$/i }).click();

    await expect(page.getByText(/member removed/i)).toBeVisible();
  });
});

test.describe("Org switcher on the detail page", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest({
      userContext: userWithOrgMemberships(),
    });
    await data.organizations.interceptListOrganizations({ items: twoOrgs() });
    await data.organizations.interceptGetOrganization();
    await data.organizations.interceptGetMembers();
  });

  test("switching org navigates to the selected org's page", async ({ page }) => {
    await page.goto(DETAIL_URL);

    const switcher = page.getByRole("button", { name: /^Switch organization/ });
    await switcher.click();
    await page.getByRole("menuitem", { name: /globex/i }).click();

    await expect(page).toHaveURL(new RegExp(ORG_B_ID));
  });
});

test.describe("Org switcher — manage page for a member-only org", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  function ownerOfAMemberOfB() {
    return userWithOrgMemberships({
      isPlatformAdmin: false,
      roles: ["OWNER", "MEMBER"],
    });
  }

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest({
      userContext: ownerOfAMemberOfB(),
    });
    await data.organizations.interceptGetOrganization();
    await data.organizations.interceptGetMembers();
    await data.agents.interceptGetAgentsRequest();
  });

  test("switching to an org where I'm only a member leaves the manage page for that org's home, not a 403 screen", async ({
    page,
  }) => {
    await page.goto(DETAIL_URL); // org A manage page (I'm the owner)
    await expect(page.getByRole("heading", { name: /AAI Labs/i })).toBeVisible();

    const switcher = page.getByRole("button", { name: /^Switch organization/ });
    await switcher.click();
    await page.getByRole("menuitem", { name: /globex/i }).click();

    // The guard redirects to org B's home instead of /members (which would 403).
    await expect(page).toHaveURL(new RegExp(`/dashboard/${ORG_B_ID}$`));
    await expect(page).not.toHaveURL(/\/members/);
  });
});

test.describe("Org switcher (platform_admin)", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest({
      userContext: userWithOrgMemberships(),
    });
    await data.organizations.interceptListOrganizations({
      items: [
        ...twoOrgs(),
        {
          ...twoOrgs()[0],
          id: "55555555-5555-4555-8555-555555555555",
          name: "Umbrella",
        },
      ],
    });
  });

  test("lists only memberships and switches the active one", async ({ page }) => {
    await page.goto(ORGS_URL);

    const switcher = page.getByRole("button", { name: /^Switch organization/ });
    await expect(switcher).toContainText("Platform");

    await switcher.click();
    const switcherMenu = page.getByRole("menu");
    await expect(switcherMenu.getByRole("menuitem", { name: /aai labs/i })).toBeVisible();
    await expect(switcherMenu.getByRole("menuitem", { name: /globex/i })).toBeVisible();
    await expect(switcherMenu.getByRole("menuitem", { name: /umbrella/i })).toHaveCount(0);

    await switcherMenu.getByRole("menuitem", { name: /globex/i }).click();
    await expect(page).toHaveURL(new RegExp(`/dashboard/${ORG_B_ID}$`));
  });
});

test.describe("Set password (accept invite)", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.auth.interceptLogoutRequest();
    // An invitee follows the link while logged OUT. The page must be public: a 401 from
    // /auth/me must NOT bounce them to /login (regression — it used to).
    await data.users.interceptGetUserContextRequest({ unauthorized: true });
    await data.organizations.interceptSetPassword();
  });

  test("rejects a link with no token", async ({ page }) => {
    await page.goto("/set-password");
    await expect(page.getByText(/invalid invite link/i)).toBeVisible();
  });

  test("sets a password from a valid invite token", async ({ page }) => {
    await page.goto("/set-password?token=invite-token-123");

    await page.getByLabel(/full name/i).fill("Jane Doe");
    await page.getByLabel(/^new password$/i).fill("StrongPass123");
    await page.getByLabel(/^confirm password$/i).fill("StrongPass123");

    // Tie the assertion to the durable signals — the set-password POST completing and
    // the redirect — rather than the success toast, which is created in the same tick as
    // router.push("/login") and can be dropped on a slow (CI) renderer mid-navigation.
    await Promise.all([
      page.waitForResponse((r) => r.url().includes("/api/v1/auth/set-password") && r.request().method() === "POST"),
      page.getByRole("button", { name: /^set password$/i }).click(),
    ]);

    await expect(page).toHaveURL(/\/login/);
    await expect(page.getByText(/please log in to continue/i)).toBeVisible();
  });
});

test.describe("Forgot / reset password", () => {
  let data: DataSupport;
  test.use({ storageState: { cookies: [], origins: [] } });

  test.beforeEach(async ({ page }) => {
    data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.auth.interceptLogoutRequest();
    // Public pages: reached while logged out, so a 401 must not redirect to /login.
    await data.users.interceptGetUserContextRequest({ unauthorized: true });
    await data.auth.interceptForgotPasswordRequest();
    await data.auth.interceptResetPasswordRequest();
  });

  test("forgot password shows a check-your-email confirmation", async ({ page }) => {
    await page.goto("/forgot-password");

    await page.getByLabel(/email/i).fill("someone@example.com");
    await page.getByRole("button", { name: /send reset link/i }).click();

    await expect(page.getByText(/check your email/i)).toBeVisible();
    await expect(page.getByText("someone@example.com")).toBeVisible();
  });

  test("reset password rejects a link with no token", async ({ page }) => {
    await page.goto("/reset-password");
    await expect(page.getByText(/invalid reset link/i)).toBeVisible();
  });

  test("resets a password from a valid token", async ({ page }) => {
    await page.goto("/reset-password?token=reset-token-123");

    await page.getByLabel(/^new password$/i).fill("StrongPass123");
    await page.getByLabel(/^confirm password$/i).fill("StrongPass123");
    await page.getByRole("button", { name: /^reset password$/i }).click();

    await expect(page.getByText(/please log in to continue/i)).toBeVisible();
    await expect(page).toHaveURL(/\/login/);
  });
});

test.describe("Organization rename", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  for (const role of ["OWNER", "ADMIN"]) {
    test(`${role} can rename and refresh the selector`, async ({ page }) => {
      // Given an organization owner or admin viewing its management page.
      const data = new DataSupport(page);
      const context = userWithOrgMemberships({ isPlatformAdmin: false, roles: [role, "MEMBER"] });
      await data.auth.interceptRefreshRequest();
      await data.users.interceptGetUserContextRequest({ userContext: context });
      await data.organizations.interceptGetMembers();
      const state = await data.organizations.interceptRenameOrganization();
      await page.goto(DETAIL_URL);
      const detail = new OrganizationDetailPage(page);
      await detail.openRename();
      await expect(detail.name).toHaveValue("AAI Labs");
      (context.organization_users[0].organization as { name: string }).name = "Renamed Org";
      // When they save a new display name with surrounding whitespace.
      await detail.rename("  Renamed Org  ");
      // Then the trimmed name appears in the heading and organization selector.
      await expect(detail.dialog).not.toBeVisible();
      expect(state.payload).toEqual({ name: "Renamed Org" });
      await expect(page.getByRole("heading", { name: "Renamed Org", exact: true })).toBeVisible();
      await expect(page.getByRole("button", { name: /^Switch organization/ })).toContainText("Renamed Org");
    });
  }

  test("validates names, preserves failed edits, and discards cancelled edits", async ({ page }) => {
    const data = new DataSupport(page);
    await data.auth.interceptRefreshRequest();
    await data.users.interceptGetUserContextRequest();
    await data.organizations.interceptGetMembers();
    const state = await data.organizations.interceptRenameOrganization({ status: 500 });
    await page.goto(DETAIL_URL);
    const detail = new OrganizationDetailPage(page);
    await detail.openRename();
    for (const name of ["   ", "ab", "a".repeat(256)]) {
      await detail.rename(name);
      await expect(detail.dialog.getByRole("alert")).toBeVisible();
      expect(state.payload).toBeUndefined();
    }
    await detail.rename("New name");
    await expect(page.getByText("Unable to rename organization", { exact: true })).toBeVisible();
    await expect(detail.name).toHaveValue("New name");
    await detail.cancel();
    await detail.openRename();
    await expect(detail.name).toHaveValue("AAI Labs");
  });
});
