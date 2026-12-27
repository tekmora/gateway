package main

import (
	"errors"
	"fmt"
	"net/url"
	"slices"
	"strconv"
	"strings"
	"time"
)

var errHelp = errors.New("help requested")

type optionKind uint8

const (
	dateOption optionKind = iota
	integerOption
)

type optionSpec struct {
	queryName string
	kind      optionKind
	min       int
	max       int
}

type routeSpec struct {
	path    string
	options map[string]optionSpec
}

type invocation struct {
	target string
	route  routeSpec
	query  url.Values
}

var (
	dateRangeOptions = map[string]optionSpec{
		"--start-date": {queryName: "start_date", kind: dateOption},
		"--end-date":   {queryName: "end_date", kind: dateOption},
	}
	healthHistoryOptions = map[string]optionSpec{
		"--limit":  {queryName: "limit", kind: integerOption, min: 1, max: 100},
		"--offset": {queryName: "offset", kind: integerOption, min: 0, max: 1_000_000},
	}
)

var routes = map[string]routeSpec{
	"auto-router-benchmarks": {path: "/auto_router/benchmarks", options: dateRangeOptions},
	"models":                 {path: "/model/info"},
	"users":                  {path: "/user/list", options: pagedOptions("page_size", 100)},
	"keys":                   {path: "/key/list", options: pagedOptions("size", 100)},
	"organizations":          {path: "/organization/list"},
	"route-inventory":        {path: "/routes"},
	"health-license":         {path: "/health/license"},
	"health-backlog":         {path: "/health/backlog"},
	"health-shared-status":   {path: "/health/shared-status"},
	"health-history": {
		path:    "/health/history",
		options: healthHistoryOptions,
	},
	"health-latest": {path: "/health/latest"},
	"usage-organizations": {
		path:    "/organization/daily/activity",
		options: activityOptions(1000),
	},
	"usage-tags": {
		path:    "/tag/daily/activity",
		options: activityOptions(1000),
	},
	"usage-tag-spend": {
		path:    "/global/spend/tags",
		options: dateRangeOptions,
	},
}

func pagedOptions(sizeQuery string, maxSize int) map[string]optionSpec {
	return map[string]optionSpec{
		"--page":      {queryName: "page", kind: integerOption, min: 1, max: 10_000},
		"--page-size": {queryName: sizeQuery, kind: integerOption, min: 1, max: maxSize},
	}
}

func activityOptions(maxSize int) map[string]optionSpec {
	options := pagedOptions("page_size", maxSize)
	for name, spec := range dateRangeOptions {
		options[name] = spec
	}
	return options
}

func parseInvocation(args []string) (invocation, error) {
	if len(args) == 0 || (len(args) == 1 && (args[0] == "help" || args[0] == "--help" || args[0] == "-h")) {
		return invocation{}, errHelp
	}
	if args[0] != "inspect" {
		return invocation{}, fmt.Errorf("unknown verb %q; only inspect is permitted", args[0])
	}
	if len(args) < 2 {
		return invocation{}, errors.New("inspect requires one allowlisted target")
	}

	target := args[1]
	route, ok := routes[target]
	if !ok {
		return invocation{}, fmt.Errorf("unknown inspection target %q", target)
	}
	query, err := parseOptions(route.options, args[2:])
	if err != nil {
		return invocation{}, fmt.Errorf("invalid %s inspection: %w", target, err)
	}
	return invocation{target: target, route: route, query: query}, nil
}

func parseOptions(specs map[string]optionSpec, args []string) (url.Values, error) {
	query := make(url.Values)
	seen := make(map[string]bool)
	for i := 0; i < len(args); i++ {
		name, value, hasValue := strings.Cut(args[i], "=")
		spec, ok := specs[name]
		if !ok {
			return nil, fmt.Errorf("option %q is not allowed", name)
		}
		if seen[name] {
			return nil, fmt.Errorf("option %q was repeated", name)
		}
		if !hasValue {
			i++
			if i >= len(args) {
				return nil, fmt.Errorf("option %q requires a value", name)
			}
			value = args[i]
		}
		if value == "" || strings.HasPrefix(value, "--") {
			return nil, fmt.Errorf("option %q requires a value", name)
		}
		normalized, err := validateOption(spec, value)
		if err != nil {
			return nil, fmt.Errorf("option %q: %w", name, err)
		}
		seen[name] = true
		query.Set(spec.queryName, normalized)
	}

	if err := validateDateRange(query); err != nil {
		return nil, err
	}
	return query, nil
}

func validateOption(spec optionSpec, value string) (string, error) {
	switch spec.kind {
	case dateOption:
		parsed, err := time.Parse("2006-01-02", value)
		if err != nil || parsed.Format("2006-01-02") != value {
			return "", errors.New("must be an exact YYYY-MM-DD date")
		}
		return value, nil
	case integerOption:
		parsed, err := strconv.Atoi(value)
		if err != nil || parsed < spec.min || parsed > spec.max {
			return "", fmt.Errorf("must be an integer from %d through %d", spec.min, spec.max)
		}
		return strconv.Itoa(parsed), nil
	default:
		return "", errors.New("unsupported option type")
	}
}

func validateDateRange(query url.Values) error {
	startText, hasStart := query["start_date"]
	endText, hasEnd := query["end_date"]
	if hasStart != hasEnd {
		return errors.New("--start-date and --end-date must be supplied together")
	}
	if !hasStart {
		return nil
	}
	start, _ := time.Parse("2006-01-02", startText[0])
	end, _ := time.Parse("2006-01-02", endText[0])
	if end.Before(start) {
		return errors.New("--end-date must not precede --start-date")
	}
	if end.Sub(start) > 366*24*time.Hour {
		return errors.New("date range must not exceed 366 days")
	}
	return nil
}

func usageText() string {
	targets := make([]string, 0, len(routes))
	for target := range routes {
		targets = append(targets, target)
	}
	slices.Sort(targets)
	return "usage: cordana-litellmctl inspect <target> [allowlisted options]\n\n" +
		"targets:\n  " + strings.Join(targets, "\n  ") + "\n\n" +
		"options vary by target: --start-date YYYY-MM-DD, --end-date YYYY-MM-DD, " +
		"--page N, --page-size N, --limit N, --offset N\n\n" +
		"configuration (required; no CLI origin or token flags):\n" +
		"  origin: $XDG_CONFIG_HOME/cordana/litellm/origin (or ~/.config/cordana/litellm/origin)\n" +
		"  token:  $XDG_CONFIG_HOME/cordana/litellm/read-token (or ~/.config/cordana/litellm/read-token)\n" +
		"  launcher pair: CORDANA_LITELLM_ORIGIN_FILE with CORDANA_LITELLM_TOKEN_FILE or CORDANA_LITELLM_TOKEN_FD\n"
}
