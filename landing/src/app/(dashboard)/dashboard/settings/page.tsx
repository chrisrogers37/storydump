import { Blend } from "lucide-react";
import { getSessionToken } from "@/lib/session";
import { requireWorkspacePage } from "@/lib/page-guards";
import { WorkspacePageScope } from "@/components/dashboard/workspace-context-boundary";
import { targetFetch } from "@/lib/target-api";
import { workspaceFetch } from "@/lib/workspaces";
import { workspaceEditorKey } from "@/lib/workspace-context";
import { restoreDeadline } from "@/lib/workspace-deletion";
import {
  deriveSettings,
  type AccountsResponse,
  type DriveStatusResponse,
  type SourcesResponse,
  type StatsResponse,
  type WorkspaceConfig,
} from "@/lib/dashboard-payloads";
import { RouterUnavailable } from "@/components/workspace/router-unavailable";
import { TabsContent } from "@/components/ui/tabs";
import { GeneralTab, WorkspaceSettings } from "@/components/dashboard/settings/general-tab";
import { RetrySettings, ScheduleDraftProvider } from "@/components/dashboard/settings/schedule-draft";
import { ApprovalsCard } from "@/components/dashboard/settings/approvals-card";
import { MixDrafts } from "@/components/dashboard/settings/mix-drafts";
import { SettingsEditorReads } from "@/components/dashboard/settings/editor-read-state";
import { SettingsNavigation, SettingsTabSelection, SettingsTabs, VisitedSettingsPanel } from "@/components/dashboard/settings/settings-tabs";
import { AccountConnectionScope, AccountsTab } from "@/components/dashboard/settings/accounts-tab";
import type { BindingsResponse, MembersResponse } from "@/lib/types";
import { MembersCard } from "@/components/dashboard/settings/members-card";
import { hasActiveTelegramGroup } from "@/lib/members";
import { CategoryWeightsCard } from "@/components/dashboard/settings/category-weights-card";
import { SourceMixCard } from "@/components/dashboard/settings/source-mix-card";
import type { CategoryMixResponse } from "@/lib/category-mix";
import { parseSourceMix } from "@/lib/source-mix";
import { IntegrationsTab } from "@/components/dashboard/settings/integrations-tab";
import { HostedOwnerConnections, OwnerStopScope } from "@/components/dashboard/settings/owner-connections";
import { OwnerConnectionRestart } from "@/components/dashboard/settings/owner-connections-restart";
import { ApiTokensTab } from "@/components/dashboard/settings/api-tokens-tab";
import { tokenRowsFrom } from "@/lib/tokens";
import { InviteMember } from "@/components/dashboard/settings/invite-member";
import { pendingInvitationsFrom } from "@/lib/invitations";
import { SettingsHeader } from "@/components/dashboard/page-headers";
import { ScrollToHash } from "@/components/dashboard/scroll-to-hash";
import { APPROVALS_ID, POSTING_MIX_ID } from "@/lib/fragment-scroll";
import { resolveSettingsDestination, type SettingsSearch } from "@/lib/dashboard-links";
import { settingsSection } from "@/lib/settings-sections";
import { PROVIDER_SETTINGS, type ConnectionProvider } from "@/lib/provider-settings";
import { PassiveSettingsTask } from "@/components/dashboard/settings/passive-task";
import { ProviderInspection } from "@/components/dashboard/settings/provider-inspection";
import { ConnectionResultBanner } from "@/components/dashboard/settings/connection-result-banner";
import { parseConnectionResult } from "@/lib/connection-result";
import { listedDriveSources } from "@/lib/drive";
import { settingsAccounts, settingsBindings, settingsDrive, settingsLegacyMix, settingsMembers, settingsSources, settingsStats, settingsWorkspace } from "@/lib/settings-reads";

export const metadata = { title: "Settings" };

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
  const membership = session.workspaces.find((w) => w.id === workspaceId);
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
  async function inspectProvider(provider: ConnectionProvider | null, fromReturn: boolean) {
    // A flag can identify the task, never the origin workspace or a grant.
    const resource = provider === "instagram" ? "accounts" : provider === "drive" ? "drive" : null;
    const [read, sourcesRead] = await Promise.all([
      resource ? workspaceFetch(resource, workspaceId) : null,
      // Whether a folder is still to be added.
      provider === "drive" ? workspaceFetch("sources", workspaceId) : null,
    ]);
    const data = read?.ok ? read.data : null;
    const sources = sourcesRead?.ok ? settingsSources(sourcesRead.data) : null;
    return (
      <WorkspacePageScope scope={context}>
        <ProviderInspection workspaceId={workspaceId} fromReturn={fromReturn} several={session.workspaces?.length !== 1}
          isAdmin={membership?.role === "owner" || membership?.role === "admin"} status={
          provider === "instagram" ? { provider, accounts: settingsAccounts(data) }
            : provider === "drive" ? { provider, drive: settingsDrive(data), folders: sources && listedDriveSources(sources).length }
            : { provider }
        } />
      </WorkspacePageScope>
    );
  }
  if (destination.kind === "inspection") return inspectProvider(destination.provider, destination.fromReturn);

  const { tab: initialTab, provider } = destination;
  // Only the original person, workspace and returning session can read it.
  // Keep that historical answer independent of the shared editor reads.
  const resultRead = provider.kind === "result"
    ? await workspaceFetch(`connection-results/${provider.id}`, workspaceId)
    : null;
  const connectionResult = resultRead?.ok ? parseConnectionResult(resultRead.data) : null;
  const historyUnavailable = provider.kind === "result" && !connectionResult;
  // Keep the editor boundary mounted. An unread receipt authorizes neither
  // account attribution nor a live editor, so wait for a verified Settings read.
  const readEditor = <T,>(path: string) => historyUnavailable ? null : workspaceFetch<T>(path, workspaceId);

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
  ] = await Promise.all([
    readEditor<WorkspaceConfig>(""),
    readEditor<AccountsResponse>("accounts"),
    readEditor<SourcesResponse>("sources"),
    readEditor<BindingsResponse>("bindings"),
    readEditor<MembersResponse>("members"),
    readEditor<StatsResponse>("stats"),
    readEditor<DriveStatusResponse>("drive"),
    readEditor<CategoryMixResponse & { protocol_version?: unknown }>("category-mix"),
    // The one TENANT-LESS read on this page: a person's tokens are theirs,
    // not a workspace's, so it is `targetFetch` with the session token
    // rather than `workspaceFetch`. Non-critical, like `drive`: a failed
    // read is a null the card names, never a bail.
    historyUnavailable ? null : targetFetch<{ tokens?: unknown }>("/me/tokens", await getSessionToken()),
    // Service identities are read only for an admin or owner. A member is
    // answered 403, and asking for a refusal to render its own absence is a
    // wasted call; `null` here is "not asked", which the card never sees
    // because it is not rendered for a member.
    isAdmin
      ? readEditor<{ tokens?: unknown }>("tokens")
      : Promise.resolve(null),
    // Pending invitations carry the invitees' addresses, and only an
    // admin can invite, so a member's page never asks for them.
    isAdmin
      ? readEditor<{ invitations?: unknown; inviting_open?: unknown }>("invitations")
      : Promise.resolve(null),
  ]);

  // The schedule and mix owners survive failed shared reads. The mix only
  // receives a usable snapshot when all shared editor reads are ready.
  function withSettingsScope(children: React.ReactNode, config?: WorkspaceConfig) {
    const editor = (
      <ScheduleDraftProvider
        actorId={session.userId}
        workspaceId={workspaceId}
        editable={isAdmin}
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
          receiptRevision={connectionResult?.currentMixRevision}
          legacy={ready ? legacyMix : null}
        >
          {children}
        </MixDrafts>
      </ScheduleDraftProvider>
    );
    return (
      <OwnerStopScope key={session.userId} userId={session.userId}>
        <WorkspacePageScope key={workspaceEditorKey(context)} scope={context}>{editor}</WorkspacePageScope>
      </OwnerStopScope>
    );
  }

  const config = configResult?.ok
    ? settingsWorkspace(configResult.data, workspaceId, context.state)
    : null;
  const accounts = accountsResult?.ok ? settingsAccounts(accountsResult.data) : null;
  const sources = sourcesResult?.ok ? settingsSources(sourcesResult.data) : null;
  const stats = statsResult?.ok ? settingsStats(statsResult.data) : null;
  const currentAccount = connectionResult && accounts?.find(({ id }) => id === connectionResult.accountId);
  const ready = !historyUnavailable && config !== null && accounts !== null && sources !== null && stats !== null &&
    (connectionResult === null || !!currentAccount);
  const drive = driveResult?.ok ? settingsDrive(driveResult.data) : null;

  const settings = deriveSettings(config, sources ?? [], stats, drive);
  const bindings = bindingsResult?.ok ? settingsBindings(bindingsResult.data) : null;
  const members = membersResult?.ok ? settingsMembers(membersResult.data) : null;
  const personalTokens = personalTokensResult?.ok
    ? completeList(personalTokensResult.data?.tokens, tokenRowsFrom)
    : null;
  const serviceTokens = serviceTokensResult?.ok
    ? completeList(serviceTokensResult.data?.tokens, tokenRowsFrom)
    : null;
  const invitations = invitationsResult?.ok
    ? completeList(invitationsResult.data?.invitations, pendingInvitationsFrom)
    : null;
  // Closed only when the read says so: a failed read leaves the form, and the API answers.
  const invitingOpen = !(invitationsResult?.ok && invitationsResult.data?.inviting_open === false);
  // The read says which protocol the workspace's mix speaks; nothing here
  // guesses it from the rows. A protocol this page does not know gets neither
  // editor: the protocol-1 card with no rows says the mix could not be loaded,
  // and writes nothing.
  const mixData = mixResult?.ok ? mixResult.data : null;
  const mixProtocol = mixData?.protocol_version;
  // A converted workspace's mix, as the cards model it; null for protocol 1 or
  // a read that could not be made. The Posting mix card draws it, and the
  // Integrations tab writes against its revision: a Drive folder picked or
  // removed moves the mix, and the API refuses a write that does not say which
  // revision it was made against.
  const sourceMix = parseSourceMix(mixData);
  const legacyMix = settingsLegacyMix(mixData);
  const revision = crypto.randomUUID();

  const fallback = provider.kind === "result" ? (
    <ProviderInspection workspaceId={workspaceId} fromReturn resumeSettings={context} status={{
      provider: "instagram", accounts: null, history: connectionResult ?? undefined,
    }} />
  ) : (
    <div className="space-y-6">
      <SettingsHeader />
      {initialTab === "connections" && <>
        <OwnerConnectionRestart />
        <HostedOwnerConnections userId={session.userId} />
      </>}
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
    <SettingsEditorReads
      scope={context}
      revision={revision}
      ready={ready}
      fromReceipt={provider.kind === "result"}
      fallback={fallback}
    >
      <SettingsTabSelection initialTab={settingsSection(initialTab)}>
        <SettingsHeader />
        {ready && !connectionResult && (
          <ScrollToHash target={initialTab === "accounts" ? PROVIDER_SETTINGS.instagram.id
            : initialTab === "integrations" ? PROVIDER_SETTINGS.drive.id : undefined} />
        )}

        {ready && connectionResult && (
          <section aria-labelledby="instagram-connection-result" className="space-y-2">
            <h2 id="instagram-connection-result" tabIndex={-1} className="scroll-mt-6 font-semibold">Instagram connection result</h2>
            <ScrollToHash target="instagram-connection-result" />
            <ConnectionResultBanner
              result={connectionResult}
              workspaceId={workspaceId}
              sourceMixRevision={sourceMix?.revision ?? null}
              pastPostsAvailable={sourceMix?.pastPostsAvailable}
              editable={isAdmin}
            />
          </section>
        )}

        <SettingsTabs>
          <SettingsNavigation />

          <VisitedSettingsPanel value="general">
            <GeneralTab
              settings={settings}
              accounts={ready ? accounts ?? [] : []}
              workspaceId={workspaceId}
              workspaceState={config?.state ?? context.state}
              isOwner={isOwner && ready}
              isAdmin={isAdmin && ready}
              categoryMix={
                <section aria-labelledby={POSTING_MIX_ID} className="rounded-2xl border bg-card pt-4 sm:pt-6 [&>[data-slot=card]]:border-0">
                  <h2 id={ready ? POSTING_MIX_ID : undefined} tabIndex={-1}
                    className="page-title flex scroll-mt-6 items-center gap-2 px-4 text-lg sm:px-6 sm:text-xl">
                    <Blend className="size-5" aria-hidden />Posting mix
                  </h2>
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
            />
          </VisitedSettingsPanel>

          <VisitedSettingsPanel value="connections">
            {/* Keep recovery mounted, but invalidate a pending handoff on leaving this panel. */}
            <AccountConnectionScope key={JSON.stringify([session.userId, workspaceId])} workspaceId={workspaceId}>
              <AccountsTab accounts={accounts ?? []} workspaceId={workspaceId} isAdmin={isAdmin && ready} />
            </AccountConnectionScope>
            <IntegrationsTab
              settings={settings}
              sources={sources ?? []}
              tz={config?.tz ?? "UTC"}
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
            <HostedOwnerConnections context={context} />
          </VisitedSettingsPanel>

          <VisitedSettingsPanel value="team">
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
                  open={invitingOpen}
                  tz={config?.tz ?? "UTC"}
                />
              )}
            </MembersCard>
          </VisitedSettingsPanel>

          <VisitedSettingsPanel value="workspace">
            <WorkspaceSettings
              workspaceId={workspaceId}
              workspaceName={workspaceName}
              workspaceState={config?.state ?? context.state}
              restorableUntil={config && restoreDeadline(config)}
              isOwner={isOwner && ready}
              isAdmin={isAdmin && ready}
            />
          </VisitedSettingsPanel>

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
