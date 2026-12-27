package main

import (
	"strings"
	"testing"
)

func TestParseInvocationRejectsUnknownVerbAndPath(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name string
		args []string
		want string
	}{
		{name: "write verb", args: []string{"delete", "models"}, want: "unknown verb"},
		{name: "leading origin flag", args: []string{"--origin", "https://litellm.example.com", "inspect", "models"}, want: "unknown verb"},
		{name: "raw path", args: []string{"inspect", "/model/info"}, want: "unknown inspection target"},
		{name: "full URL target", args: []string{"inspect", "https://litellm.example.com/model/info"}, want: "unknown inspection target"},
		{name: "unlisted target", args: []string{"inspect", "settings"}, want: "unknown inspection target"},
		{name: "unlisted option", args: []string{"inspect", "models", "--path", "/user/list"}, want: "is not allowed"},
		{name: "origin override flag", args: []string{"inspect", "models", "--origin", "https://litellm.example.com"}, want: "is not allowed"},
		{name: "origin equals flag", args: []string{"inspect", "models", "--origin=https://litellm.example.com"}, want: "is not allowed"},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()
			_, err := parseInvocation(test.args)
			if err == nil || !strings.Contains(err.Error(), test.want) {
				t.Fatalf("parseInvocation(%q) error = %v, want containing %q", test.args, err, test.want)
			}
		})
	}
}

func TestPinnedRouteTable(t *testing.T) {
	t.Parallel()

	want := map[string]string{
		"auto-router-benchmarks": "/auto_router/benchmarks",
		"models":                 "/model/info",
		"users":                  "/user/list",
		"keys":                   "/key/list",
		"organizations":          "/organization/list",
		"route-inventory":        "/routes",
		"health-license":         "/health/license",
		"health-backlog":         "/health/backlog",
		"health-shared-status":   "/health/shared-status",
		"health-history":         "/health/history",
		"health-latest":          "/health/latest",
		"usage-organizations":    "/organization/daily/activity",
		"usage-tags":             "/tag/daily/activity",
		"usage-tag-spend":        "/global/spend/tags",
	}
	if len(routes) != len(want) {
		t.Fatalf("route count = %d, want %d", len(routes), len(want))
	}
	for target, path := range want {
		route, ok := routes[target]
		if !ok || route.path != path {
			t.Errorf("route %q = %+v, want path %q", target, route, path)
		}
	}
}

func TestAutoRouterBenchmarksDateRangeIsBounded(t *testing.T) {
	t.Parallel()

	request, err := parseInvocation([]string{
		"inspect", "auto-router-benchmarks",
		"--start-date", "2026-08-01",
		"--end-date", "2026-09-01",
	})
	if err != nil {
		t.Fatalf("parseInvocation() error = %v", err)
	}
	if got, want := request.query.Encode(), "end_date=2026-09-01&start_date=2026-08-01"; got != want {
		t.Fatalf("query = %q, want %q", got, want)
	}

	for _, args := range [][]string{
		{"inspect", "auto-router-benchmarks", "--start-date", "2026-08-01"},
		{"inspect", "auto-router-benchmarks", "--limit", "1"},
	} {
		if _, err := parseInvocation(args); err == nil {
			t.Fatalf("parseInvocation(%q) succeeded, want bounded-query failure", args)
		}
	}
}

func TestHealthHistoryQueryIsBounded(t *testing.T) {
	t.Parallel()

	request, err := parseInvocation([]string{
		"inspect", "health-history", "--limit", "100", "--offset", "1000000",
	})
	if err != nil {
		t.Fatalf("parseInvocation() error = %v", err)
	}
	if got, want := request.query.Encode(), "limit=100&offset=1000000"; got != want {
		t.Fatalf("query = %q, want %q", got, want)
	}

	for _, args := range [][]string{
		{"inspect", "health-history", "--limit", "101"},
		{"inspect", "health-history", "--offset", "1000001"},
		{"inspect", "health-history", "--model", "some-model"},
	} {
		if _, err := parseInvocation(args); err == nil {
			t.Fatalf("parseInvocation(%q) succeeded, want bounded-query failure", args)
		}
	}
}

func TestParseInvocationBuildsBoundedQuery(t *testing.T) {
	t.Parallel()

	request, err := parseInvocation([]string{
		"inspect", "usage-organizations",
		"--start-date", "2026-07-01",
		"--end-date=2026-07-21",
		"--page", "2",
		"--page-size", "1000",
	})
	if err != nil {
		t.Fatalf("parseInvocation() error = %v", err)
	}
	want := "end_date=2026-07-21&page=2&page_size=1000&start_date=2026-07-01"
	if got := request.query.Encode(); got != want {
		t.Fatalf("query = %q, want %q", got, want)
	}
}

func TestParseInvocationBoundsDateRange(t *testing.T) {
	t.Parallel()

	_, err := parseInvocation([]string{
		"inspect", "usage-organizations",
		"--start-date", "2025-01-01",
		"--end-date", "2026-07-21",
	})
	if err == nil || !strings.Contains(err.Error(), "366 days") {
		t.Fatalf("parseInvocation() error = %v, want bounded-range failure", err)
	}
}
