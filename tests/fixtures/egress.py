"""Policy copies for offline provider fakes and individual guard tests."""

from dataclasses import replace

from src.services.target.egress import EgressPolicy


def policy_without(policy: EgressPolicy, **flags: bool) -> EgressPolicy:
    return replace(policy, **flags)
