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
import { MixDrafts } from "@/components/dashboard/settings/mix-drafts";
import { SettingsEditorReads } from "@/components/dashboard/settings/editor-read-state";
import { GeneralSettingsPanel, SettingsTabSelection, SettingsTabs } from "@/components/dashboard/settings/settings-tabs";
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
import { settingsAccounts, settingsBindings, settingsDrive, settingsLegacyMix, settingsMembers, settingsSources, settingsStats, settingsWorkspace } from "@/lib/settings-reads";

/** Shared reads keep the current layout. Individual editors decide whether
 * the saved value, positive role and operation-specific prerequisites are known.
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
  const hasMembership = membership?.role === "owner" || membership?.role === "admin" || membership?.role === "member";
  const isOwner = membership?.role === "owner";
  const isAdmin = isOwner || membership?.role === "admin";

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

  // The schedule and mix owners survive failed shared reads. The mix only
  // receives a usable snapshot when all shared editor reads are ready.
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
        <MixDrafts
          scope={context}
          editable={isAdmin}
          readId={revision}
          source={ready ? sourceMix : null}
          legacy={ready ? legacyMix : null}
        >
          {children}
        </MixDrafts>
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

  const config = configResult.ok
    ? settingsWorkspace(configResult.data, workspaceId, context.state)
    : null;
  const accounts = accountsResult.ok ? settingsAccounts(accountsResult.data) : null;
  const sources = sourcesResult.ok ? settingsSources(sourcesResult.data) : null;
  const stats = statsResult.ok ? settingsStats(statsResult.data) : null;
  const ready = config !== null && accounts !== null && sources !== null && stats !== null;
  const drive = driveResult.ok ? settingsDrive(driveResult.data) : null;

  const settings = deriveSettings(config, sources ?? [], stats, drive);
  const bindings = bindingsResult.ok ? settingsBindings(bindingsResult.data) : null;
  const members = membersResult.ok ? settingsMembers(membersResult.data) : null;
  const personalTokens = personalTokensResult.ok
    ? completeList(personalTokensResult.data?.tokens, tokenRowsFrom)
    : null;
  const serviceTokens = serviceTokensResult?.ok
    ? completeList(serviceTokensResult.data?.tokens, tokenRowsFrom)
    : null;
  const invitations = invitationsResult?.ok
    ? completeList(invitationsResult.data?.invitations, pendingInvitationsFrom)
    : null;
  const connectionResult = ready && connectionResultRead?.ok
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
  const legacyMix = settingsLegacyMix(mixData);
  const revision = crypto.randomUUID();

  const fallback = !ready && (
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
        <RouterUnavailable what="Settings" detail="We couldn’t load all your settings. Try again to check the saved values." />
        <RetrySettings />
      </div>
    </div>
  );

  return withSettingsScope(
    <SettingsEditorReads scope={context} revision={revision} ready={ready} fallback={fallback}>
      {/* Keep recovery across tab changes, inside the hold for unavailable reads. */}
      <AccountConnectionScope key={JSON.stringify([session.userId, workspaceId])} workspaceId={workspaceId}>
        <SettingsTabSelection initialTab={initialTab}>
          <SettingsHeader />
          {ready && provider.kind === "none" && <ScrollToHash />}

          {ready && !connectionResult && instagramRecovery}

          {connectionResult && <ConnectionResultBanner result={connectionResult} workspaceId={workspaceId} />}

          {ready && provider.kind === "drive" && drive?.status === "active" && (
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

            <GeneralSettingsPanel>
              <a href="#approvals" className="text-sm font-medium underline underline-offset-4">Jump to Approvals</a>
              <GeneralTab
                settings={settings}
                workspaceId={workspaceId}
                workspaceName={workspaceName}
                workspaceState={config?.state ?? context.state}
                restorableUntil={config?.restorable_until ?? null}
                isOwner={isOwner && ready}
                isAdmin={isAdmin && ready}
                categoryMix={
                  <section aria-labelledby={POSTING_MIX_ID} className="space-y-3">
                    <h2 id={ready ? POSTING_MIX_ID : undefined} tabIndex={-1} className="scroll-mt-6 font-semibold">Posting mix</h2>
                    {mixProtocol === 2 ? (
                      // A conflict refresh updates the current read without remounting the draft.
                      <SourceMixCard
                        workspaceId={workspaceId}
                        data={ready ? sourceMix : null}
                        editable={isAdmin && ready}
                      />
                    ) : (
                      <CategoryWeightsCard
                        workspaceId={workspaceId}
                        data={ready ? legacyMix : null}
                        editable={isAdmin && ready}
                      />
                    )}
                  </section>
                }
                approvals={
                  <ApprovalsCard
                    anchor={ready}
                    // Not keyed on the positions, as the mix card is on its rows:
                    // a remount after each choice would take the focus off the
                    // control just used. The card takes the re-read in place.
                    workspaceId={workspaceId}
                    position={settings.approval_mode}
                    sources={sources ?? []}
                    apiPublishing={settings.enable_instagram_api}
                    // Positions are an admin's, held for a member like the
                    // mix card's weights.
                    editable={isAdmin && ready}
                  />
                }
                members={
                  <MembersCard
                    workspaceId={workspaceId}
                    members={members}
                    currentUserId={session.userId}
                    canRemove={isAdmin && ready}
                    telegramGroupLinked={hasActiveTelegramGroup(bindings)}
                  >
                    {isAdmin && (
                      <InviteMember
                        workspaceId={workspaceId}
                        invitations={invitations}
                        tz={config?.tz ?? "UTC"}
                      />
                    )}
                  </MembersCard>
                }
              />
            </GeneralSettingsPanel>

            <TabsContent value="accounts">
              <AccountsTab key={workspaceId} accounts={accounts ?? []} workspaceId={workspaceId} isAdmin={isAdmin && ready} />
            </TabsContent>

            <TabsContent value="integrations">
              <IntegrationsTab
                settings={settings}
                sources={sources ?? []}
                drive={drive}
                mix={sourceMix}
                mixEstablished={sourceMix !== null || legacyMix !== null}
                canSync={ready && hasMembership}
                bindings={bindings}
                workspaceId={workspaceId}
                telegramLinked={session.telegramLinked}
                telegramDisplayName={session.telegramDisplayName}
                isAdmin={isAdmin && ready}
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
                isAdmin={isAdmin && ready}
              />
            </TabsContent>
          </SettingsTabs>
        </SettingsTabSelection>
      </AccountConnectionScope>
    </SettingsEditorReads>,
    ready ? config : undefined,
  );
}

/** The shared parsers may omit invalid rows for other screens. Settings
 * requires a complete list before treating it as a current editor read. */
function completeList<T>(raw: unknown, parse: (raw: unknown) => T[] | null) {
  const rows = parse(raw);
  return Array.isArray(raw) && rows?.length === raw.length ? rows : null;
}
