package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestClientDoesNotFollowRedirect(t *testing.T) {
	t.Parallel()

	var targetHits atomic.Int32
	target := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, _ *http.Request) {
		targetHits.Add(1)
		writer.Header().Set("Content-Type", "application/json")
		fmt.Fprint(writer, `{}`)
	}))
	t.Cleanup(target.Close)
	origin := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		http.Redirect(writer, request, target.URL, http.StatusFound)
	}))
	t.Cleanup(origin.Close)

	client, err := newLiteLLMClient(origin.URL, "redirect-test-token", true, nil)
	if err != nil {
		t.Fatalf("newLiteLLMClient() error = %v", err)
	}
	request, err := parseInvocation([]string{"inspect", "models"})
	if err != nil {
		t.Fatalf("parseInvocation() error = %v", err)
	}
	_, err = client.inspect(context.Background(), request)
	if err == nil || !strings.Contains(err.Error(), "redirect refused") {
		t.Fatalf("inspect() error = %v, want redirect refusal", err)
	}
	if got := targetHits.Load(); got != 0 {
		t.Fatalf("redirect target received %d requests, want zero", got)
	}
}

// TestClientRedactsCredentialAndSensitiveFields checks that only safe fields reach stdout.
func TestClientRedactsCredentialAndSensitiveFields(t *testing.T) {
	t.Parallel()

	const token = "never-print-this-token"
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		if request.Method != http.MethodGet || request.URL.Path != "/model/info" || request.URL.RawQuery != "" {
			t.Errorf("request = %s %s, want GET /model/info", request.Method, request.URL.RequestURI())
		}
		if got := request.Header.Get("Authorization"); got != "Bearer "+token {
			t.Errorf("Authorization header did not contain the expected test credential")
		}
		if got, want := request.Header.Get("User-Agent"), "cordana-litellmctl/0.3 (LiteLLM v1.115.1; source e52bd401869cea105660e70d5232ea2a9219e33a)"; got != want {
			t.Errorf("User-Agent = %q, want %q", got, want)
		}
		writer.Header().Set("Content-Type", "application/json")
		fmt.Fprintf(writer, `{"safe":"visible","api_key":%q,%q:"key-value","nested":{"echo":%q,"password":"different-secret","aws_secret_access_key":"third-secret"}}`, token, "field-"+token, "prefix-"+token+"-suffix")
	}))
	t.Cleanup(server.Close)

	client, err := newLiteLLMClient(server.URL, token, true, nil)
	if err != nil {
		t.Fatalf("newLiteLLMClient() error = %v", err)
	}
	request, err := parseInvocation([]string{"inspect", "models"})
	if err != nil {
		t.Fatalf("parseInvocation() error = %v", err)
	}
	payload, err := client.inspect(context.Background(), request)
	if err != nil {
		t.Fatalf("inspect() error = %v", err)
	}
	output := string(payload)
	if strings.Contains(output, token) || strings.Contains(output, "different-secret") || strings.Contains(output, "third-secret") {
		t.Fatalf("redacted output disclosed a secret: %s", output)
	}
	if !strings.Contains(output, `"safe":"visible"`) || strings.Count(output, redactedValue) < 5 {
		t.Fatalf("redacted output = %s", output)
	}
}

func TestClientDoesNotDiscloseErrorBody(t *testing.T) {
	t.Parallel()

	const token = "error-body-secret"
	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, _ *http.Request) {
		writer.Header().Set("Content-Type", "application/json")
		writer.WriteHeader(http.StatusUnauthorized)
		fmt.Fprintf(writer, `{"detail":%q}`, token)
	}))
	t.Cleanup(server.Close)

	client, err := newLiteLLMClient(server.URL, token, true, nil)
	if err != nil {
		t.Fatalf("newLiteLLMClient() error = %v", err)
	}
	request, _ := parseInvocation([]string{"inspect", "models"})
	_, err = client.inspect(context.Background(), request)
	if err == nil || strings.Contains(err.Error(), token) || err.Error() != "LiteLLM returned HTTP 401" {
		t.Fatalf("inspect() error = %q, want redacted HTTP status", err)
	}
}

func TestClientBoundsResponseBody(t *testing.T) {
	t.Parallel()

	server := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, _ *http.Request) {
		writer.Header().Set("Content-Type", "application/json")
		fmt.Fprint(writer, `{"payload":"`)
		fmt.Fprint(writer, strings.Repeat("x", int(maxResponseBytes)))
		fmt.Fprint(writer, `"}`)
	}))
	t.Cleanup(server.Close)

	client, err := newLiteLLMClient(server.URL, "body-limit-token", true, nil)
	if err != nil {
		t.Fatalf("newLiteLLMClient() error = %v", err)
	}
	request, _ := parseInvocation([]string{"inspect", "models"})
	_, err = client.inspect(context.Background(), request)
	if err == nil || !strings.Contains(err.Error(), "exceeds") {
		t.Fatalf("inspect() error = %v, want body limit", err)
	}
}

func TestClientRejectsNonTLSProductionOrigin(t *testing.T) {
	t.Parallel()

	_, err := newLiteLLMClient("http://127.0.0.1:4000", "test-token", false, nil)
	if err == nil || !strings.Contains(err.Error(), "HTTPS") {
		t.Fatalf("newLiteLLMClient() error = %v, want HTTPS requirement", err)
	}
}

// TestRedactWalkPositiveNestedStructures checks that secrets and sensitive fields are redacted in nested objects and arrays.
func TestRedactWalkPositiveNestedStructures(t *testing.T) {
	t.Parallel()

	const secret = "walk-pos-secret"
	raw := fmt.Sprintf(
		`{"safe":"keep","count":7,"items":["clean",%q,{"authorization":"Bearer other","nested_list":[%q,"plain"]},{"api-key":"k1","refresh_token":"rt1","credentials":{"raw":%q}}]}`,
		"in-slice-"+secret,
		secret+"-tail",
		secret,
	)
	redacted, err := redactPayload([]byte(raw), secret)
	if err != nil {
		t.Fatalf("redactPayload() error = %v", err)
	}
	text := string(redacted)
	for _, forbidden := range []string{secret, "Bearer other", "k1", "rt1"} {
		if strings.Contains(text, forbidden) {
			t.Fatalf("redacted output leaked %q: %s", forbidden, text)
		}
	}
	for _, expected := range []string{
		`"safe":"keep"`,
		`"count":7`,
		`"in-slice-[REDACTED]"`,
		`"[REDACTED]-tail"`,
		`"credentials":"[REDACTED]"`,
	} {
		if !strings.Contains(text, expected) {
			t.Fatalf("redacted output missing %s: %s", expected, text)
		}
	}
}

// TestRedactWalkNegativeUnchangedWithoutSecrets checks that a payload without secrets stays unchanged.
func TestRedactWalkNegativeUnchangedWithoutSecrets(t *testing.T) {
	t.Parallel()

	raw := `{"author":"alice","items":["alpha",{"active":true,"empty":null,"note":"clean"}],"key_count":42,"model":"cordana/auto","tokenized":false}`
	before, err := decodeJSON([]byte(raw))
	if err != nil {
		t.Fatalf("decodeJSON(before) error = %v", err)
	}
	output, err := redactPayload([]byte(raw), "unmatched-secret-token")
	if err != nil {
		t.Fatalf("redactPayload() error = %v", err)
	}
	if strings.Contains(string(output), redactedValue) {
		t.Fatalf("redactPayload() unexpectedly redacted output: %s", output)
	}
	after, err := decodeJSON(output)
	if err != nil {
		t.Fatalf("decodeJSON(after) error = %v", err)
	}
	if !reflect.DeepEqual(after, before) {
		t.Fatalf("decoded value changed: got %#v, want %#v", after, before)
	}
}

// TestRedactWalkBoundaryDeepNesting checks that deeply nested payloads are walked without recursion.
func TestRedactWalkBoundaryDeepNesting(t *testing.T) {
	t.Parallel()

	const (
		secret = "tok-deep-walk-99"
		depth  = 10_000
	)
	leaf := map[string]any{
		"echo":    "pre-" + secret + "-post",
		"api_key": "sensitive-leaf",
		"safe":    "untouched",
	}
	var root any = leaf
	for level := 0; level < depth; level++ {
		if level%2 == 0 {
			root = []any{root}
		} else {
			root = map[string]any{"next": root}
		}
	}
	if err := redactJSON(root, secret); err != nil {
		t.Fatalf("redactJSON() at depth %d error = %v", depth, err)
	}
	if leaf["echo"] != "pre-[REDACTED]-post" || leaf["api_key"] != redactedValue || leaf["safe"] != "untouched" {
		t.Fatalf("leaf after deep redaction = %#v", leaf)
	}
}

// TestRedactWalkBoundarySecretAsMapKey checks that object keys holding the secret are renamed.
func TestRedactWalkBoundarySecretAsMapKey(t *testing.T) {
	t.Parallel()

	const secret = "tok-abc-123"
	payload := map[string]any{
		secret:                    "exact-key-safe-val",
		secret + "-mid-" + secret: "val-" + secret,
		"password_" + secret:      "raw-password",
		"group_" + secret:         map[string]any{"token": "nested-tok", "echo": secret},
	}
	if err := redactJSON(payload, secret); err != nil {
		t.Fatalf("redactJSON() error = %v", err)
	}
	for key := range payload {
		if strings.Contains(key, secret) {
			t.Fatalf("unredacted map key %q survived", key)
		}
	}
	if payload[redactedValue] != "exact-key-safe-val" ||
		payload["[REDACTED]-mid-[REDACTED]"] != "val-[REDACTED]" ||
		payload["password_[REDACTED]"] != redactedValue {
		t.Fatalf("unexpected renamed map entries: %#v", payload)
	}
	nested, ok := payload["group_[REDACTED]"].(map[string]any)
	if !ok || nested["token"] != redactedValue || nested["echo"] != redactedValue {
		t.Fatalf("nested renamed map = %#v", payload["group_[REDACTED]"])
	}

	overlap := map[string]any{"item_REDACTED": "v_REDACTED"}
	if err := redactJSON(overlap, "REDACTED"); err != nil {
		t.Fatalf("redactJSON(overlap) error = %v", err)
	}
	if len(overlap) != 1 || overlap["item_[REDACTED]"] != "v_[REDACTED]" {
		t.Fatalf("overlap map = %#v, want single item_[REDACTED] entry", overlap)
	}
}

// TestRedactWalkRejectsExcessiveNodeCount checks that a walk past maxRedactNodes fails closed.
func TestRedactWalkRejectsExcessiveNodeCount(t *testing.T) {
	t.Parallel()

	var node any = "leaf"
	for level := 0; level < 21; level++ {
		node = []any{node, node}
	}
	if err := redactJSON(node, "node-limit-secret"); err == nil {
		t.Fatal("redactJSON() error = nil, want node limit error")
	}
	_, err := encodeRedactedValue(node, "node-limit-secret")
	if err == nil || err.Error() != "LiteLLM response too deeply nested or large" {
		t.Fatalf("encodeRedactedValue() error = %v, want too deeply nested or large", err)
	}
}

// TestRedactWalkSensitiveFieldJudgedOnOriginalKey checks that a key whose
// sensitive suffix is the secret itself keeps its value redacted after the rename.
func TestRedactWalkSensitiveFieldJudgedOnOriginalKey(t *testing.T) {
	t.Parallel()

	payload := map[string]any{"api_token": "raw-value", "plain": "kept"}
	if err := redactJSON(payload, "token"); err != nil {
		t.Fatalf("redactJSON() error = %v", err)
	}
	if len(payload) != 2 || payload["api_[REDACTED]"] != redactedValue || payload["plain"] != "kept" {
		t.Fatalf("payload = %#v, want api_[REDACTED] redacted and plain kept", payload)
	}
}

// TestRedactWalkRenameCollisionIsDeterministic checks that renames run after
// the map loop: an old key equal to another entry's new key never clobbers it.
func TestRedactWalkRenameCollisionIsDeterministic(t *testing.T) {
	t.Parallel()

	for run := 0; run < 64; run++ {
		payload := map[string]any{"item_REDACTED": 1, "item_[REDACTED]": 2}
		if err := redactJSON(payload, "REDACTED"); err != nil {
			t.Fatalf("redactJSON() error = %v", err)
		}
		if len(payload) != 2 || payload["item_[REDACTED]"] != 1 || payload["item_[[REDACTED]]"] != 2 {
			t.Fatalf("run %d: payload = %#v, want item_[REDACTED]=1 and item_[[REDACTED]]=2", run, payload)
		}
	}
}

func TestSecureHTTPClientEnforcesTLSAndTransportBounds(t *testing.T) {
	t.Parallel()

	httpClient := secureHTTPClient()
	if httpClient.Timeout != totalRequestTimeout {
		t.Fatalf("Timeout = %v, want %v", httpClient.Timeout, totalRequestTimeout)
	}
	transport, ok := httpClient.Transport.(*http.Transport)
	if !ok {
		t.Fatalf("Transport = %T, want *http.Transport", httpClient.Transport)
	}
	if transport.TLSClientConfig == nil || transport.TLSClientConfig.MinVersion != tls.VersionTLS12 || transport.TLSClientConfig.InsecureSkipVerify {
		t.Fatalf("TLSClientConfig = %+v, want MinVersion TLS 1.2 and strict verification", transport.TLSClientConfig)
	}
	if transport.Proxy != nil || !transport.DisableCompression {
		t.Fatalf("proxyConfigured=%t DisableCompression=%v, want nil proxy and compression disabled", transport.Proxy != nil, transport.DisableCompression)
	}
	if transport.MaxResponseHeaderBytes != 64*1024 || transport.MaxIdleConns != 4 || transport.MaxIdleConnsPerHost != 2 || transport.MaxConnsPerHost != 2 {
		t.Fatalf("unexpected connection/header bounds: %+v", transport)
	}
}

func TestProductionTLSVerificationAndHTTPSOriginBinding(t *testing.T) {
	t.Parallel()

	const token = "tls-origin-bound-token"
	server := httptest.NewTLSServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		if request.TLS == nil || request.TLS.Version < tls.VersionTLS12 {
			t.Errorf("negotiated TLS = %+v, want TLS 1.2+", request.TLS)
		}
		if request.URL.Path != "/health/history" || request.URL.RawQuery != "limit=5" {
			t.Errorf("request URI = %s, want /health/history?limit=5", request.URL.RequestURI())
		}
		if request.Header.Get("Authorization") != "Bearer "+token {
			t.Errorf("missing expected Authorization header")
		}
		writer.Header().Set("Content-Type", "application/json")
		fmt.Fprintf(writer, `{"records":[{"ok":true,"echo":%q}]}`, token)
	}))
	t.Cleanup(server.Close)

	invocation, err := parseInvocation([]string{"inspect", "health-history", "--limit", "5"})
	if err != nil {
		t.Fatalf("parseInvocation() error = %v", err)
	}
	untrustedClient, err := newProductionClient(server.URL, token)
	if err != nil {
		t.Fatalf("newProductionClient() error = %v", err)
	}
	if _, err := untrustedClient.inspect(context.Background(), invocation); err == nil {
		t.Fatal("inspect() succeeded against untrusted certificate, want TLS verification failure")
	}

	pool := x509.NewCertPool()
	pool.AddCert(server.Certificate())
	trustedHTTP := secureHTTPClient()
	trustedHTTP.Transport.(*http.Transport).TLSClientConfig.RootCAs = pool
	boundClient, err := newLiteLLMClient(server.URL, token, false, trustedHTTP)
	if err != nil {
		t.Fatalf("newLiteLLMClient() error = %v", err)
	}
	payload, err := boundClient.inspect(context.Background(), invocation)
	if err != nil {
		t.Fatalf("inspect() error = %v", err)
	}
	if strings.Contains(string(payload), token) || !strings.Contains(string(payload), redactedValue) {
		t.Fatalf("unexpected TLS inspection output: %s", payload)
	}
}

func TestConfigureHTTPClientCapsTimeoutAndOverridesRedirect(t *testing.T) {
	t.Parallel()

	var targetHits atomic.Int32
	target := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, _ *http.Request) {
		targetHits.Add(1)
		writer.Header().Set("Content-Type", "application/json")
		fmt.Fprint(writer, `{}`)
	}))
	t.Cleanup(target.Close)
	origin := httptest.NewServer(http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		http.Redirect(writer, request, target.URL, http.StatusTemporaryRedirect)
	}))
	t.Cleanup(origin.Close)

	permissive := &http.Client{
		Timeout:       5 * time.Minute,
		CheckRedirect: func(_ *http.Request, _ []*http.Request) error { return nil },
	}
	client, err := newLiteLLMClient(origin.URL, "cap-redirect-token", true, permissive)
	if err != nil {
		t.Fatalf("newLiteLLMClient() error = %v", err)
	}
	if client.http.Timeout != totalRequestTimeout {
		t.Fatalf("Timeout = %v, want %v", client.http.Timeout, totalRequestTimeout)
	}
	request, _ := parseInvocation([]string{"inspect", "models"})
	if _, err := client.inspect(context.Background(), request); err == nil || !strings.Contains(err.Error(), "redirect refused") {
		t.Fatalf("inspect() error = %v, want redirect refusal", err)
	}
	if targetHits.Load() != 0 {
		t.Fatalf("redirect target hits = %d, want 0", targetHits.Load())
	}
}

func TestResponseRejectsNonJSONTrailingScalarAndExpandedOversize(t *testing.T) {
	t.Parallel()

	if err := requireJSONContentType("text/html; charset=utf-8"); err == nil {
		t.Fatal("requireJSONContentType(text/html) succeeded, want non-JSON rejection")
	}
	if _, err := redactPayload([]byte(`{"ok":true}{"extra":true}`), "tok"); err == nil {
		t.Fatal("redactPayload(trailing JSON) succeeded, want invalid JSON error")
	}
	if _, err := redactPayload([]byte(`"scalar-root"`), "tok"); err == nil || !strings.Contains(err.Error(), "unsupported JSON root") {
		t.Fatalf("redactPayload(scalar) error = %v, want unsupported JSON root", err)
	}

	repeats := int(maxResponseBytes)/4 + 1
	expanded := `{"v":"` + strings.Repeat("s", repeats) + `"}`
	if int64(len(expanded)) >= maxResponseBytes {
		t.Fatalf("raw test payload %d must start below maxResponseBytes", len(expanded))
	}
	if _, err := redactPayload([]byte(expanded), "s"); err == nil || !strings.Contains(err.Error(), "exceeds the output limit") {
		t.Fatalf("redactPayload(expanded) error = %v, want output limit error", err)
	}
}
