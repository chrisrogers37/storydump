import { getSessionToken } from "@/lib/session";
import { requireWorkspacePage } from "@/lib/page-guards";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { targetFetch } from "@/lib/target-api";
import { workspaceFetch } from "@/lib/workspaces";
import {
  deriveSettings,
  type AccountsResponse,
  type DriveStatusResponse,
  type SourcesResponse,
  type StatsResponse,
  type WorkspaceConfig,
} from "@/lib/dashboard-payloads";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { GeneralTab } from "@/components/dashboard/settings/general-tab";
import { RetrySettings, ScheduleDraftProvider } from "@/components/dashboard/settings/schedule-draft";
import { ApprovalsCard } from "@/components/dashboard/settings/approvals-card";
import { SettingsTabSelection, SettingsTabs } from "@/components/dashboard/settings/settings-tabs";
import { AccountConnectionScope, AccountsTab } from "@/components/dashboard/settings/accounts-tab";
import type { BindingsResponse, MembersResponse } from "@/lib/types";
import { MembersCard } from "@/components/dashboard/settings/members-card";
import { hasActiveTelegramGroup } from "@/lib/members";
import { CategoryWeightsCard } from "@/components/dashboard/settings/category-weights-card";
import { SourceMixCard } from "@/components/dashboard/settings/source-mix-card";
import type { CategoryMixResponse } from "@/lib/category-mix";
import { parseSourceMix } from "@/lib/source-mix";
import { IntegrationsTab } from "@/components/dashboard/settings/integrations-tab";
import { ApiTokensTab } from "@/components/dashboard/settings/api-tokens-tab";
import { Notice } from "@/components/ui/notice";
import { tokenRowsFrom } from "@/lib/tokens";
import { InviteMember } from "@/components/dashboard/settings/invite-member";
import { pendingInvitationsFrom } from "@/lib/invitations";
import { SettingsHeader } from "@/components/dashboard/page-headers";
import { ScrollToHash } from "@/components/dashboard/scroll-to-hash";
import { APPROVALS_ID, POSTING_MIX_ID } from "@/lib/fragment-scroll";
import { resolveSettingsDestination, type SettingsSearch } from "@/lib/dashboard-links";
import { PassiveSettingsTask } from "@/components/dashboard/settings/passive-task";
import { ConnectionResultBanner } from "@/components/dashboard/settings/connection-result-banner";
import { parseConnectionResult } from "@/lib/connection-result";
import { RESOLVED_IN } from "@/lib/conditions";
import { WorkspaceReadActions } from "@/components/workspace/workspace-read-actions";

/**
 * Settings — every tab writes. General is the command client, Accounts
 * adds and removes destinations (and `disable_account`), Integrations
 * connects and disconnects Drive and mints Telegram links, API tokens mints
 * and revokes.
 *
 * ── No `editable` flag ─────────────────────────────────────────────────
 *
 * Every control on these tabs has its route: the General writes are on the
 * command client, `disconnect_account` is a built `COMMAND_SPECS` row and
 * Integrations calls it, `sync_now` is wired, Drive connects per workspace
 * against a per-workspace route (workspace Drive grant), and there is no switch-account
 * control. A permanently-true flag is the mirror image of a
 * permanently-false one, and neither survives a reader asking what it
 * would take to flip it.
 *
 * Individual controls including the schedule, posting mix and approvals
 * take their role floor from the session's membership.
 *
 * ── There is no page-level read-only banner, deliberately ──────────────────
 *
 * A banner would make a single claim about every tab, and no tab is
 * read-only. Where a single control is held off, the tab that owns it says
 * so at the control — which is where a reader meets it; a page-level
 * restatement could only ever be a coarser copy of that, and one more thing
 * to keep true.
 *
 * ── The bail is hard, and it is not the whole guard ─────────────────────────
 *
 * A partial render here is actively harmful: a toggle drawn from a default
 * rather than from the workspace shows the wrong current value, and someone
 * will change it to match what they see.
 *
 * But the bail catches only a fetch that FAILED. A field missing from a
 * response that SUCCEEDED walks straight past it, which is how `?? false`
 * would render "Auto-sync disabled" as a fact about a workspace from a column
 * that does not exist. `deriveSettings` is the other half of that guard: it
 * resolves every field once and leaves the unsourced ones `Unavailable`.
 */
export default async function SettingsPage({
  searchParams,
}: {
  searchParams: Promise<SettingsSearch>;
}) {
  const destination = resolveSettingsDestination(await searchParams);
  const { session, workspaceId, context } = await requireWorkspacePage();

  // Use the selected workspace from the same session read as the dashboard.
  const membership = session.workspaces?.find((w) => w.id === workspaceId);
  if (destination.kind === "passive") {
    return (
      <WorkspacePageScope scope={context}>
        <PassiveSettingsTask
          task={destination.task}
          issue={destination.issue}
          membership={membership ?? null}
        />
      </WorkspacePageScope>
    );
  }
  const { tab: initialTab, provider } = destination;
  const workspaceName = membership?.name ?? "";
  // The Delete / Restore card is owner-only. An unknown role — the
  // list was unreachable — hides it: a delete control whose refusal we cannot
  // predict is worse than a missing one, and the port refuses non-owners anyway.
  const isOwner = membership?.role === "owner";
  // Service identities are minted, listed and revoked by admins and owners.
  // A member is not shown that card at all: the API answers them 403, and a
  // card whose every control is refused is worse than none. An unknown role —
  // the list was unreachable — hides it too.
  const isAdmin = membership?.role === "owner" || membership?.role === "admin";

  const [
    configResult,
    accountsResult,
    sourcesResult,
    bindingsResult,
    membersResult,
    statsResult,
    driveResult,
    mixResult,
    personalTokensResult,
    serviceTokensResult,
    invitationsResult,
    connectionResultRead,
  ] = await Promise.all([
    workspaceFetch<WorkspaceConfig>("", workspaceId),
    workspaceFetch<AccountsResponse>("accounts", workspaceId),
    workspaceFetch<SourcesResponse>("sources", workspaceId),
    workspaceFetch<BindingsResponse>("bindings", workspaceId),
    workspaceFetch<MembersResponse>("members", workspaceId),
    workspaceFetch<StatsResponse>("stats", workspaceId),
    workspaceFetch<DriveStatusResponse>("drive", workspaceId),
    workspaceFetch<CategoryMixResponse & { protocol_version?: unknown }>(
      "category-mix",
      workspaceId,
    ),
    // The one TENANT-LESS read on this page: a person's tokens are theirs,
    // not a workspace's, so it is `targetFetch` with the session token
    // rather than `workspaceFetch`. Non-critical, like `drive`: a failed
    // read is a null the card names, never a bail.
    targetFetch<{ tokens?: unknown }>("/me/tokens", await getSessionToken()),
    // Service identities are read only for an admin or owner. A member is
    // answered 403, and asking for a refusal to render its own absence is a
    // wasted call; `null` here is "not asked", which the card never sees
    // because it is not rendered for a member.
    isAdmin
      ? workspaceFetch<{ tokens?: unknown }>("tokens", workspaceId)
      : Promise.resolve(null),
    // Pending invitations carry the invitees' addresses, and only an
    // admin can invite, so a member's page never asks for them.
    isAdmin
      ? workspaceFetch<{ invitations?: unknown }>("invitations", workspaceId)
      : Promise.resolve(null),
    // Non-critical, like `drive`: a result that is not there, expired or is
    // not this session's is a 404, and no banner.
    provider.kind === "result"
      ? workspaceFetch<unknown>(`connection-results/${provider.id}`, workspaceId)
      : Promise.resolve(null),
  ]);

  // Keep both the schedule draft and Instagram recovery above the tabs and
  // the unavailable view. A tab remount must not re-enable an old account list.
  function withSettingsScope(children: React.ReactNode, config?: WorkspaceConfig) {
    const editor = (
      <ScheduleDraftProvider
        actorId={session.userId}
        workspaceId={workspaceId}
        editable={session.workspaces == null ? null : isAdmin}
        read={config?.id === workspaceId ? {
          posts_per_day: config.posts_per_day,
          posting_hours_start: config.posting_hours_start,
          posting_hours_end: config.posting_hours_end,
          tz: config.tz,
        } : null}
      >
        <AccountConnectionScope key={JSON.stringify([session.userId, workspaceId])} workspaceId={workspaceId}>
          {children}
        </AccountConnectionScope>
      </ScheduleDraftProvider>
    );
    return <WorkspacePageScope scope={context}>{editor}</WorkspacePageScope>;
  }

  const instagramRecovery = (provider.kind === "instagram" || provider.kind === "result") && (
    <Notice>
      <WorkspaceReadActions
        workspaceId={workspaceId}
        actions={[{ href: RESOLVED_IN.accounts.href, label: "Open Accounts" }]}
      >
        <p>Check Accounts in the workspace where you started.</p>
        <a href="/workspaces" className="underline underline-offset-2">Choose workspace</a>
      </WorkspaceReadActions>
    </Notice>
  );

  // All four, for the reason above: every tab on this screen renders current
  // state, so any one of them missing means some control shows a value that is
  // not the workspace's.
  if (
    !configResult.ok || !configResult.data ||
    !accountsResult.ok || !accountsResult.data ||
    !sourcesResult.ok || !sourcesResult.data ||
    !statsResult.ok || !statsResult.data
  ) {
    return withSettingsScope(
      <div className="space-y-6">
        <SettingsHeader />
        {instagramRecovery}
        {initialTab === "general" && (
          <>
            <ScrollToHash />
            <a href="#approvals" className="text-sm font-medium underline underline-offset-4">Jump to Approvals</a>
            <div className="space-y-4">
              <section aria-labelledby={POSTING_MIX_ID}>
                <h2 id={POSTING_MIX_ID} tabIndex={-1} className="scroll-mt-6 font-semibold">Posting mix</h2>
                <p className="text-sm text-muted-foreground">Posting mix is temporarily unavailable.</p>
              </section>
              <section aria-labelledby={APPROVALS_ID}>
                <h2 id={APPROVALS_ID} tabIndex={-1} className="scroll-mt-6 font-semibold">Approvals</h2>
                <p className="text-sm text-muted-foreground">Approval settings are temporarily unavailable.</p>
              </section>
            </div>
          </>
        )}
        <div className="text-center">
          <RouterUnavailable what="Settings" detail="We couldn’t load all your settings. Try again to check the saved schedule." />
          <RetrySettings />
        </div>
      </div>,
    );
  }

  // The grant is one read; a failed read is a null the card names, not a
  // redirect — every other tab stands without it.
  const drive = driveResult.ok ? driveResult.data.drive : null;
  const sources = sourcesResult.data.sources ?? [];
  const settings = deriveSettings(configResult.data, sources, statsResult.data, drive);
  const accounts = accountsResult.data.accounts ?? [];
  // Read once for two cards: Integrations lists the bindings, and Members
  // reminds that a removed person is still in a bound group. `null` = unread.
  const bindings = bindingsResult.ok
    ? (bindingsResult.data.bindings ?? [])
    : null;
  // `tokenRowsFrom` is the same reshape the proxy applies, so the tab sees
  // one row shape whether a list came from this read or from the browser.
  // A list that is not a list is `null` — "could not be loaded" — not `[]`.
  const personalTokens = personalTokensResult.ok
    ? tokenRowsFrom(personalTokensResult.data?.tokens)
    : null;
  const serviceTokens = serviceTokensResult?.ok
    ? tokenRowsFrom(serviceTokensResult.data?.tokens)
    : null;
  const invitations = invitationsResult?.ok
    ? pendingInvitationsFrom(invitationsResult.data?.invitations)
    : null;
  const connectionResult = connectionResultRead?.ok
    ? parseConnectionResult(connectionResultRead.data)
    : null;
  // The read says which protocol the workspace's mix speaks; nothing here
  // guesses it from the rows. A protocol this page does not know gets neither
  // editor: the protocol-1 card with no rows says the mix could not be loaded,
  // and writes nothing.
  const mixData = mixResult.ok ? mixResult.data : null;
  const mixProtocol = mixData?.protocol_version;
  // A converted workspace's mix, as the cards model it; null for protocol 1 or
  // a read that could not be made. The Posting mix card draws it, and the
  // Integrations tab writes against its revision: a Drive folder picked or
  // removed moves the mix, and the API refuses a write that does not say which
  // revision it was made against.
  const sourceMix = parseSourceMix(mixData);
  const legacyMix =
    mixData &&
    (mixProtocol === undefined || mixProtocol === 1) &&
    Array.isArray(mixData.rows)
      ? mixData
      : null;

  return withSettingsScope(
    <SettingsTabSelection initialTab={initialTab}>
      <SettingsHeader />
      {provider.kind === "none" && <ScrollToHash />}

      {!connectionResult && instagramRecovery}

      {connectionResult && <ConnectionResultBanner result={connectionResult} workspaceId={workspaceId} />}

      {provider.kind === "drive" && (
        <Notice tone="success">
          <span className="font-medium">Google Drive access was granted.</span>{" "}
          The grant completed, so an empty library is not a failed connection.
          Its current state is shown on the Google Drive card under
          Integrations.
        </Notice>
      )}

      <SettingsTabs>
        <TabsList>
          <TabsTrigger value="general">General</TabsTrigger>
          <TabsTrigger value="accounts">Accounts</TabsTrigger>
          <TabsTrigger value="integrations">Integrations</TabsTrigger>
          <TabsTrigger value="tokens">API tokens</TabsTrigger>
        </TabsList>

        <TabsContent value="general">
          <a href="#approvals" className="text-sm font-medium underline underline-offset-4">Jump to Approvals</a>
          <GeneralTab
            settings={settings}
            workspaceId={workspaceId}
            workspaceName={workspaceName}
            workspaceState={configResult.data.state}
            restorableUntil={configResult.data.restorable_until}
            isOwner={isOwner}
            categoryMix={
              <section aria-labelledby={POSTING_MIX_ID} className="space-y-3">
                <h2 id={POSTING_MIX_ID} tabIndex={-1} className="scroll-mt-6 font-semibold">Posting mix</h2>
                {mixProtocol === 2 ? (
                  // A conflict refresh updates the current read without remounting the draft.
                  <SourceMixCard
                    workspaceId={workspaceId}
                    data={sourceMix}
                    editable={isAdmin}
                  />
                ) : (
                  // The legacy editor remounts when its saved rows change.
                  <CategoryWeightsCard
                    key={mixResult.ok ? JSON.stringify(mixResult.data?.rows ?? null) : "unavailable"}
                    workspaceId={workspaceId}
                    data={legacyMix}
                    editable={isAdmin}
                  />
                )}
              </section>
            }
            approvals={
              <ApprovalsCard
                // Not keyed on the positions, as the mix card is on its rows:
                // a remount after each choice would take the focus off the
                // control just used. The card takes the re-read in place.
                workspaceId={workspaceId}
                position={settings.approval_mode}
                sources={sources}
                apiPublishing={settings.enable_instagram_api}
                // Positions are an admin's, held for a member like the
                // mix card's weights.
                editable={isAdmin}
              />
            }
            members={
              <MembersCard
                workspaceId={workspaceId}
                members={
                  membersResult.ok ? (membersResult.data.members ?? []) : null
                }
                currentUserId={session.userId}
                canRemove={isAdmin}
                telegramGroupLinked={hasActiveTelegramGroup(bindings)}
              >
                {isAdmin && (
                  <InviteMember
                    workspaceId={workspaceId}
                    invitations={invitations}
                    tz={configResult.data.tz ?? "UTC"}
                  />
                )}
              </MembersCard>
            }
          />
        </TabsContent>

        {/*
          No `editable` here: Connect and Remove are real and ungated inside
          the tab (Remove = `disable_account`), so the tab has nothing that is
          pending.
        */}
        <TabsContent value="accounts">
          <AccountsTab key={workspaceId} accounts={accounts} workspaceId={workspaceId} />
        </TabsContent>

        {/*
          No `editable` here either: Connect, the folder picker, Sync Now,
          Remove and Disconnect all call routes that exist (workspace Drive grant), and
          gating them would be the reads-without-writes harm inverted, hiding
          controls that work. `isAdmin` gates one control only: removing a
          Telegram group, which the API refuses below the admin floor.
        */}
        <TabsContent value="integrations">
          <IntegrationsTab
            settings={settings}
            sources={sources}
            drive={drive}
            mix={sourceMix}
            bindings={bindings}
            workspaceId={workspaceId}
            telegramLinked={session.telegramLinked}
            telegramDisplayName={session.telegramDisplayName}
            isAdmin={isAdmin}
          />
        </TabsContent>

        {/*
          API tokens: the first step of the
          first-time clock. Every write on this tab is REST at the proxy —
          a token is a resource, not a command — and every read above is
          non-critical, so the tab stands when a list could not be loaded
          and says so on the card.
        */}
        <TabsContent value="tokens">
          <ApiTokensTab
            personalTokens={personalTokens}
            serviceTokens={serviceTokens}
            workspaceId={workspaceId}
            isAdmin={isAdmin}
          />
        </TabsContent>
      </SettingsTabs>
    </SettingsTabSelection>,
    configResult.data,
  );
}
