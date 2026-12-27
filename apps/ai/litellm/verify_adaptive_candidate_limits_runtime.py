#!/usr/bin/env python3
"""Exercise LiteLLM logical and physical token-limit filtering without providers."""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import litellm
from litellm import Router
from litellm.router_strategy.complexity_router.complexity_router import (
    ComplexityRouter,
)
from litellm.router_strategy.complexity_router.config import (
    ComplexityRouterConfig,
    ComplexityTier,
)


def _router_instance() -> MagicMock:
    router = MagicMock()
    router.enable_pre_call_checks = True
    router.model_list = [
        {
            "model_name": "small",
            "litellm_params": {
                "model": "openai/small",
                "input_cost_per_token": 0.0,
            },
            "model_info": {
                "adaptive_router_preferences": {
                    "quality_tier": 1,
                    "strengths": [],
                },
                "max_input_tokens": 32,
                "max_output_tokens": 128,
            },
        },
        {
            "model_name": "large",
            "litellm_params": {
                "model": "openai/large",
                "input_cost_per_token": 0.0,
            },
            "model_info": {
                "adaptive_router_preferences": {
                    "quality_tier": 3,
                    "strengths": [],
                },
                "max_input_tokens": 512,
                "max_output_tokens": 256,
            },
        },
    ]
    router.model_name_to_deployment_indices = {"small": [0], "large": [1]}
    return router


def verify_default_is_inert() -> None:
    if ComplexityRouterConfig().candidate_token_limit_filter is not False:
        raise AssertionError("candidate token-limit filter changed the upstream default")


def verify_adaptive_cold_start_filters_before_sampling() -> None:
    router = ComplexityRouter(
        model_name="adaptive",
        litellm_router_instance=_router_instance(),
        complexity_router_config={
            "adaptive": True,
            "candidate_token_limit_filter": True,
            "tiers": {"SIMPLE": ["small", "large"]},
        },
    )
    request_kwargs = {
        "metadata": {},
        "max_completion_tokens": 200,
        "tools": [
            {
                "type": "function",
                "function": {"name": "probe", "parameters": {}},
            }
        ],
    }
    messages = [{"role": "user", "content": "inspect this request"}]
    with patch("litellm.token_counter", return_value=100) as counter:
        picked = router._soft_floor_pick(
            ComplexityTier.SIMPLE,
            "inspect this request",
            request_kwargs,
            resolved_messages=messages,
        )
    if picked != "large":
        raise AssertionError(f"incompatible adaptive candidate was selected: {picked}")
    counter.assert_called_once_with(
        messages=messages,
        tools=request_kwargs["tools"],
        tool_choice=None,
    )
    evidence = request_kwargs["metadata"][
        "complexity_router_candidate_token_filter"
    ]
    if evidence["eligible_models"] != ["large"]:
        raise AssertionError(f"unexpected eligible candidates: {evidence}")
    if evidence["excluded_models"] != [
        {"model": "small", "reason": "input_limit_exceeded"}
    ]:
        raise AssertionError(f"unexpected exclusion evidence: {evidence}")


def verify_nonadaptive_selection_uses_same_filter() -> None:
    router = ComplexityRouter(
        model_name="ordinary",
        litellm_router_instance=_router_instance(),
        complexity_router_config={
            "candidate_token_limit_filter": True,
            "tiers": {"SIMPLE": ["small", "large"]},
        },
    )
    messages = [{"role": "user", "content": "hi"}]
    with patch("litellm.token_counter", return_value=100):
        picked = asyncio.run(
            router._pick_model_for_tier(
                ComplexityTier.SIMPLE,
                messages,
                messages,
                {"max_output_tokens": 200},
            )
        )
    if picked != "large":
        raise AssertionError(f"incompatible ordinary candidate was selected: {picked}")


def verify_unknown_contracts_fail_closed() -> None:
    instance = _router_instance()
    instance.model_list[0]["model_info"].pop("max_input_tokens")
    instance.model_list[0]["model_info"].pop("max_output_tokens")
    router = ComplexityRouter(
        model_name="ordinary",
        litellm_router_instance=instance,
        complexity_router_config={
            "candidate_token_limit_filter": True,
            "tiers": {"SIMPLE": ["small"]},
        },
    )
    try:
        with patch("litellm.token_counter", return_value=10):
            router._filter_candidate_models(
                ("small",),
                [{"role": "user", "content": "hi"}],
                {},
            )
    except ValueError as error:
        if "No complexity-router candidate" not in str(error):
            raise
    else:
        raise AssertionError("unknown deployment contract did not fail closed")


def _verify_token_count_includes_tools(
    router: Router, messages: list[dict[str, str]]
) -> None:
    """The physical count passes tools and tool_choice to the token counter."""
    tools = [
        {"type": "function", "function": {"name": "probe", "parameters": {}}}
    ]
    tool_choice = {"type": "function", "function": {"name": "probe"}}
    with patch("litellm.token_counter", return_value=10) as counter:
        count = router._count_pre_call_check_tokens(
            messages=messages,
            input=None,
            tools=tools,
            tool_choice=tool_choice,
        )
    if count != 10:
        raise AssertionError(f"unexpected physical token count: {count}")
    counter.assert_called_once_with(
        messages=messages,
        tools=tools,
        tool_choice=tool_choice,
    )


def _verify_output_envelope_is_enforced(
    router: Router, messages: list[dict[str, str]]
) -> None:
    """Only the deployment whose output limit covers the request survives."""
    deployments = [
        {
            "litellm_params": {"model": "gpt-3.5-turbo"},
            "model_info": {
                "id": "small",
                "max_input_tokens": 512,
                "max_output_tokens": 128,
            },
        },
        {
            "litellm_params": {"model": "gpt-3.5-turbo"},
            "model_info": {
                "id": "large",
                "max_input_tokens": 512,
                "max_output_tokens": 256,
            },
        },
        {
            "litellm_params": {"model": "gpt-3.5-turbo"},
            "model_info": {"id": "unknown"},
        },
    ]
    with patch.object(
        router,
        "get_router_model_info",
        side_effect=lambda deployment, **_kwargs: deployment["model_info"],
    ):
        filtered = router._pre_call_checks(
            model="m",
            healthy_deployments=deployments,
            messages=messages,
            request_kwargs={
                "max_completion_tokens": 200,
                "metadata": {
                    "complexity_router_candidate_token_filter": {
                        "input_tokens": 10
                    }
                },
            },
            input_token_count=10,
        )
    if [deployment["model_info"]["id"] for deployment in filtered] != ["large"]:
        raise AssertionError(f"physical output envelope was not enforced: {filtered}")


def verify_physical_filter_counts_tools_and_output_budget() -> None:
    """Token counting and the output envelope both use the physical contract."""
    router = Router(
        model_list=[
            {"model_name": "m", "litellm_params": {"model": "gpt-3.5-turbo"}}
        ],
        enable_pre_call_checks=True,
    )
    messages = [{"role": "user", "content": "hi"}]
    _verify_token_count_includes_tools(router, messages)
    _verify_output_envelope_is_enforced(router, messages)


def verify_physical_recount_failure_stays_closed() -> None:
    router = Router(
        model_list=[
            {"model_name": "m", "litellm_params": {"model": "gpt-3.5-turbo"}}
        ],
        enable_pre_call_checks=True,
    )
    with (
        patch.object(
            router,
            "get_router_model_info",
            return_value={"max_input_tokens": 5},
        ),
        patch("litellm.token_counter", side_effect=ValueError("bad input")),
    ):
        try:
            asyncio.run(
                router._acount_pre_call_check_tokens(
                    model="m",
                    healthy_deployments=[
                        {
                            "litellm_params": {"model": "gpt-3.5-turbo"},
                            "model_info": {"id": "limited"},
                        }
                    ],
                    messages=[{"role": "user", "content": "hi"}],
                    input=None,
                    request_kwargs={
                        "metadata": {
                            "complexity_router_candidate_token_filter": {
                                "input_tokens": 10
                            }
                        }
                    },
                )
            )
        except ValueError as error:
            if "could not verify the physical deployment" not in str(error):
                raise
        else:
            raise AssertionError("physical recount failure did not fail closed")


def main() -> int:
    verify_default_is_inert()
    verify_adaptive_cold_start_filters_before_sampling()
    verify_nonadaptive_selection_uses_same_filter()
    verify_unknown_contracts_fail_closed()
    verify_physical_filter_counts_tools_and_output_budget()
    verify_physical_recount_failure_stays_closed()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
