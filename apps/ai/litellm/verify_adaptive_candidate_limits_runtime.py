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
    """Provide two logical candidates with different token budgets."""
    router = MagicMock()
    router.settings.return_value.enable_pre_call_checks = True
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
    router.registry.return_value.deployments.side_effect = lambda model_name, **_: [
        item for item in router.model_list if item["model_name"] == model_name
    ]
    return router


def verify_default_is_inert() -> None:
    if ComplexityRouterConfig().candidate_token_limit_filter is not False:
        raise AssertionError("candidate token-limit filter changed the upstream default")


def verify_pre_call_checks_required() -> None:
    """Refuse strict filtering when the physical check is disabled."""
    instance = _router_instance()
    instance.settings.return_value.enable_pre_call_checks = False
    try:
        ComplexityRouter(
            model_name="misconfigured",
            ctx=instance,
            complexity_router_config={
                "candidate_token_limit_filter": True,
                "tiers": {"SIMPLE": ["small"]},
            },
        )
    except ValueError as error:
        if "requires Router enable_pre_call_checks" not in str(error):
            raise
    else:
        raise AssertionError("candidate filtering accepted disabled physical checks")


def verify_adaptive_cold_start_filters_before_sampling() -> None:
    """Exclude undersized candidates before sampling without history."""
    router = ComplexityRouter(
        model_name="adaptive",
        ctx=_router_instance(),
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
        fit = asyncio.run(router._context_window_placement(
            ComplexityTier.SIMPLE, messages, request_kwargs
        ))
        picked = router._soft_floor_pick(
            ComplexityTier.SIMPLE,
            "inspect this request",
            request_kwargs,
            fit_filter=fit.holdable_models,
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
    """Check ordinary placement against the same strict token budgets."""
    router = ComplexityRouter(
        model_name="ordinary",
        ctx=_router_instance(),
        complexity_router_config={
            "candidate_token_limit_filter": True,
            "tiers": {"SIMPLE": ["small", "large"]},
        },
    )
    messages = [{"role": "user", "content": "hi"}]
    with patch("litellm.token_counter", return_value=100):
        request = {"max_output_tokens": 200}
        fit = asyncio.run(router._context_window_placement(
            ComplexityTier.SIMPLE, messages, request
        ))
        picked = asyncio.run(
            router._pick_model_for_tier(
                ComplexityTier.SIMPLE,
                messages,
                messages,
                request,
                allowed_models=fit.allowed_models,
            )
        )
    if picked != "large":
        raise AssertionError(f"incompatible ordinary candidate was selected: {picked}")


def verify_metadata_shapes() -> None:
    """Treat null as absent, preserve existing metadata and reject incompatible values."""
    router = ComplexityRouter(
        model_name="ordinary",
        ctx=_router_instance(),
        complexity_router_config={
            "candidate_token_limit_filter": True,
            "tiers": {"SIMPLE": ["small", "large"]},
        },
    )
    messages = [{"role": "user", "content": "hi"}]
    with patch("litellm.token_counter", return_value=100):
        for metadata in (None, {"existing": True}):
            request = {"metadata": metadata, "max_output_tokens": 200}
            asyncio.run(router._context_window_placement(ComplexityTier.SIMPLE, messages, request))
            trace = request["metadata"]["complexity_router_candidate_token_filter"]
            if trace["eligible_models"] != ["large"]:
                raise AssertionError("candidate filtering did not reach physical selection")
            if metadata is not None and not request["metadata"].get("existing"):
                raise AssertionError("existing request metadata was overwritten")
        try:
            asyncio.run(router._context_window_placement(ComplexityTier.SIMPLE, messages, {"metadata": []}))
        except ValueError as error:
            if "requires mutable metadata" not in str(error):
                raise
        else:
            raise AssertionError("invalid metadata was silently accepted")


def verify_unknown_contracts_fail_closed() -> None:
    """Reject candidates without documented token limits."""
    instance = _router_instance()
    instance.model_list[0]["model_info"].pop("max_input_tokens")
    instance.model_list[0]["model_info"].pop("max_output_tokens")
    router = ComplexityRouter(
        model_name="ordinary",
        ctx=instance,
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


def _physical_router() -> Router:
    """Build a real selection pool with one unbounded deployment."""
    return Router(
        model_list=[
            {
                "model_name": "m",
                "litellm_params": {"model": "gpt-3.5-turbo"},
                "model_info": {"id": name, **limits},
            }
            for name, limits in (
                ("small", {"max_input_tokens": 512, "max_output_tokens": 128}),
                ("large", {"max_input_tokens": 512, "max_output_tokens": 256}),
                ("unknown", {}),
            )
        ],
        enable_pre_call_checks=True,
    )


def _select(router: Router, messages: list[dict[str, str]], budget: int = 200) -> list[str]:
    """Return eligible deployment IDs for a synthetic tool request."""
    request = {
        "metadata": {"complexity_router_candidate_token_filter": {"input_tokens": 10}},
        "max_completion_tokens": budget,
        "tools": [{"type": "function", "function": {"name": "probe", "parameters": {}}}],
        "tool_choice": {"type": "function", "function": {"name": "probe"}},
    }
    selected = asyncio.run(router.select("m", request, messages=messages, kind="healthy"))
    return [record["model_info"]["id"] for record in selected]


def verify_physical_filter_counts_tools_and_output_budget() -> None:
    """Check the real Rust router selection and its Python token-count handoff."""
    router = _physical_router()
    messages = [{"role": "user", "content": "hi"}]
    with patch("litellm.token_counter", return_value=10) as counter:
        filtered = _select(router, messages)
        boundary = _select(router, messages, budget=128)
    if set(boundary) != {"small", "large"}:
        raise AssertionError(f"physical limit equality lost an eligible model: {boundary}")
    if filtered != ["large"]:
        raise AssertionError(f"physical output envelope was not enforced: {filtered}")
    if not any(call.kwargs.get("tools") and call.kwargs.get("tool_choice") for call in counter.call_args_list):
        raise AssertionError(f"physical count did not receive tools and tool_choice: {counter.call_args_list}")


def verify_physical_recount_failure_stays_closed() -> None:
    """Reject the request if physical token counting fails."""
    router = _physical_router()
    with patch("litellm.token_counter", side_effect=ValueError("bad input")):
        try:
            _select(router, [{"role": "user", "content": "hi"}])
        except ValueError as error:
            if "could not verify the physical deployment" not in str(error):
                raise
        else:
            raise AssertionError("physical recount failure did not fail closed")


def main() -> int:
    """Run logical and physical selection checks without provider calls."""
    verify_default_is_inert()
    verify_pre_call_checks_required()
    verify_adaptive_cold_start_filters_before_sampling()
    verify_nonadaptive_selection_uses_same_filter()
    verify_metadata_shapes()
    verify_unknown_contracts_fail_closed()
    verify_physical_filter_counts_tools_and_output_budget()
    verify_physical_recount_failure_stays_closed()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
