"""The database's declarative table definitions.

`TargetBase.metadata` is the table inventory that `ddl.build()` creates. Every
model module is imported here so its tables register before the builder runs.
The models define columns, defaults, constraints and indexes. The SQL files in
`src/models/target/ddl/` define roles, functions, reference rows, triggers,
row-level security, ownership and grants. Services issue SQL under a unit of
work; these models define the schema rather than ORM write behavior.
"""

from src.models.target.accounts_sources_media import (
    IgAccount,
    MediaItem,
    MediaSource,
    OAuthCredential,
    PostLock,
    ProviderQuarantine,
)
from src.models.target.auth_plane import (
    OAuthConnectionResult,
    OAuthState,
    ServiceToken,
    SessionToken,
)
from src.models.target.base import TargetBase
from src.models.target.machinery import (
    ChannelOutbox,
    CommandDedup,
    Job,
    ProviderOperation,
    RateCounter,
)
from src.models.target.intent_ledger import (
    AuditEvent,
    CategoryPostCaseMix,
    DailyPostCount,
    PostIntent,
    PostIntentTransition,
)
from src.models.target.identity_and_tenancy import (
    ChannelBinding,
    EnrollmentDecision,
    EnrollmentPolicy,
    OnboardingSession,
    SignupAdmission,
    User,
    UserIdentity,
    WaitlistEntry,
    Workspace,
    WorkspaceInvitation,
    WorkspaceMember,
    WorkspaceMemberRemoval,
)

from src.models.target.meta_receipts import (
    MetaDeletionDecision,
    MetaDeletionReceipt,
    MetaDeletionReceiptCapability,
    MetaDeletionReceiptGeneration,
    MetaDeletionReceiptScope,
    MetaIdentityMapping,
)
from src.models.target.instagram_catalog import (
    MediaSourceDestination,
    InstagramPastPostsGeneration,
    InstagramSourcePolicy,
    InstagramMediaIndex,
    InstagramMediaAsset,
    InstagramItemTombstone,
    InstagramArtifact,
    InstagramIntentProvenance,
    InstagramOperationProvenance,
)

from src.models.target.owner_connections import (
    OwnerChange,
    OwnerReadCall,
    OwnerReadConnection,
    OwnerReadIssued,
    OwnerReadPerson,
)
from src.models.target.owner_oauth import (
    OwnerReadExchange,
    OwnerReadRefresh,
    OwnerReadRetirement,
)

__all__ = [
    "OwnerChange",
    "OwnerReadCall",
    "OwnerReadConnection",
    "OwnerReadExchange",
    "OwnerReadIssued",
    "OwnerReadPerson",
    "OwnerReadRefresh",
    "OwnerReadRetirement",
    "MediaSourceDestination",
    "InstagramPastPostsGeneration",
    "InstagramSourcePolicy",
    "InstagramMediaIndex",
    "InstagramMediaAsset",
    "InstagramItemTombstone",
    "InstagramArtifact",
    "InstagramIntentProvenance",
    "InstagramOperationProvenance",
    "MetaDeletionDecision",
    "MetaDeletionReceipt",
    "MetaDeletionReceiptCapability",
    "MetaDeletionReceiptGeneration",
    "MetaDeletionReceiptScope",
    "MetaIdentityMapping",
    "TargetBase",
    "AuditEvent",
    "CategoryPostCaseMix",
    "ChannelBinding",
    "EnrollmentDecision",
    "EnrollmentPolicy",
    "ChannelOutbox",
    "CommandDedup",
    "DailyPostCount",
    "IgAccount",
    "Job",
    "MediaItem",
    "MediaSource",
    "OAuthConnectionResult",
    "OAuthCredential",
    "OAuthState",
    "OnboardingSession",
    "PostIntent",
    "PostIntentTransition",
    "PostLock",
    "ProviderOperation",
    "ProviderQuarantine",
    "RateCounter",
    "ServiceToken",
    "SessionToken",
    "SignupAdmission",
    "User",
    "UserIdentity",
    "WaitlistEntry",
    "Workspace",
    "WorkspaceInvitation",
    "WorkspaceMember",
    "WorkspaceMemberRemoval",
]
