package main

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
	"unicode"
)

const (
	pinnedLiteLLMVersion      = "v1.115.1"
	pinnedLiteLLMSourceCommit = "e52bd401869cea105660e70d5232ea2a9219e33a"
	maxResponseBytes          = int64(1024 * 1024)
	maxRedactNodes            = int(maxResponseBytes) + 1
	totalRequestTimeout       = 15 * time.Second
	redactedValue             = "[REDACTED]"
)

var errRedactNodeLimit = errors.New("LiteLLM response exceeds redaction node limit")

type liteLLMClient struct {
	origin *url.URL
	token  string
	http   *http.Client
}

type mapRename struct {
	oldKey string
	newKey string
	value  any
}

type redactWalk struct {
	stack   []any
	visited int
	secret  string
}

func newProductionClient(origin, token string) (*liteLLMClient, error) {
	return newLiteLLMClient(origin, token, false, nil)
}

// newLiteLLMClient validates origin and token and returns a client bound to that origin.
func newLiteLLMClient(origin, token string, allowTestLoopback bool, suppliedClient *http.Client) (*liteLLMClient, error) {
	parsed, err := validateOrigin(origin, allowTestLoopback)
	if err != nil {
		return nil, err
	}
	if token == "" {
		return nil, errors.New("LiteLLM credential is empty")
	}
	return &liteLLMClient{
		origin: parsed,
		token:  token,
		http:   configureHTTPClient(suppliedClient),
	}, nil
}

// validateOrigin parses origin and refuses user info, query, fragment, a path or a non-HTTPS scheme.
func validateOrigin(origin string, allowTestLoopback bool) (*url.URL, error) {
	if hasInvalidOriginSyntax(origin) {
		return nil, errors.New("invalid LiteLLM origin")
	}
	parsed, err := url.Parse(origin)
	if err != nil || hasDisallowedURLFields(parsed) || !isValidOriginHost(parsed) {
		return nil, errors.New("invalid LiteLLM origin")
	}
	if hasDisallowedOriginPath(parsed) {
		return nil, errors.New("LiteLLM origin must not contain a path")
	}
	if !isAllowedOriginScheme(parsed, allowTestLoopback) {
		return nil, errors.New("LiteLLM origin must use HTTPS")
	}
	parsed.Path = ""
	parsed.RawPath = ""
	return parsed, nil
}

func hasInvalidOriginSyntax(origin string) bool {
	if origin == "" || strings.ContainsAny(origin, "?#\\") {
		return true
	}
	for _, character := range origin {
		if unicode.IsSpace(character) || unicode.IsControl(character) {
			return true
		}
	}
	return false
}

func hasDisallowedURLFields(parsed *url.URL) bool {
	return parsed.Opaque != "" || parsed.User != nil || parsed.RawQuery != "" || parsed.ForceQuery || parsed.Fragment != ""
}

func hasDisallowedOriginPath(parsed *url.URL) bool {
	return (parsed.Path != "" && parsed.Path != "/") || (parsed.RawPath != "" && parsed.RawPath != "/")
}

func isValidOriginHost(parsed *url.URL) bool {
	if parsed.Host == "" || strings.HasSuffix(parsed.Host, ":") {
		return false
	}
	hostname := parsed.Hostname()
	if hostname == "" {
		return false
	}
	if strings.HasPrefix(parsed.Host, "[") {
		return net.ParseIP(hostname) != nil && isValidOriginPort(parsed.Port())
	}
	if net.ParseIP(hostname) == nil && !isValidDNSName(hostname) {
		return false
	}
	return isValidOriginPort(parsed.Port())
}

func isValidOriginPort(portText string) bool {
	if portText == "" {
		return true
	}
	port, err := strconv.Atoi(portText)
	return err == nil && port >= 1 && port <= 65535 && strconv.Itoa(port) == portText
}

func isValidDNSName(hostname string) bool {
	if len(hostname) == 0 || len(hostname) > 253 {
		return false
	}
	labels := strings.Split(hostname, ".")
	for _, label := range labels {
		if !isValidDNSLabel(label) {
			return false
		}
	}
	return labelHasLetter(labels[len(labels)-1])
}

func isValidDNSLabel(label string) bool {
	if len(label) == 0 || len(label) > 63 || label[0] == '-' || label[len(label)-1] == '-' {
		return false
	}
	for i := 0; i < len(label); i++ {
		ch := label[i]
		isAlphaNum := (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9')
		if !isAlphaNum && ch != '-' {
			return false
		}
	}
	return true
}

func labelHasLetter(label string) bool {
	for i := 0; i < len(label); i++ {
		ch := label[i]
		if (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') {
			return true
		}
	}
	return false
}

// isAllowedOriginScheme reports whether the scheme is HTTPS, or HTTP to loopback when tests allow it.
func isAllowedOriginScheme(parsed *url.URL, allowTestLoopback bool) bool {
	if parsed.Scheme == "https" {
		return true
	}
	return allowTestLoopback && parsed.Scheme == "http" && isLoopbackHost(parsed.Hostname())
}

// isLoopbackHost reports whether hostname is a loopback IP address or localhost.
func isLoopbackHost(hostname string) bool {
	if address := net.ParseIP(hostname); address != nil {
		return address.IsLoopback()
	}
	return hostname == "localhost"
}

// configureHTTPClient copies the supplied client or builds the secure default, caps its timeout and refuses redirects.
func configureHTTPClient(suppliedClient *http.Client) *http.Client {
	client := secureHTTPClient()
	if suppliedClient != nil {
		cloned := *suppliedClient
		client = &cloned
		if client.Timeout <= 0 || client.Timeout > totalRequestTimeout {
			client.Timeout = totalRequestTimeout
		}
	}
	client.CheckRedirect = func(_ *http.Request, _ []*http.Request) error {
		return http.ErrUseLastResponse
	}
	return client
}

func secureHTTPClient() *http.Client {
	return &http.Client{
		Transport: &http.Transport{
			Proxy:              nil,
			DisableCompression: true,
			DialContext: (&net.Dialer{
				Timeout:   3 * time.Second,
				KeepAlive: 30 * time.Second,
			}).DialContext,
			TLSClientConfig:        &tls.Config{MinVersion: tls.VersionTLS12},
			TLSHandshakeTimeout:    3 * time.Second,
			ResponseHeaderTimeout:  5 * time.Second,
			ExpectContinueTimeout:  time.Second,
			IdleConnTimeout:        30 * time.Second,
			MaxIdleConns:           4,
			MaxIdleConnsPerHost:    2,
			MaxConnsPerHost:        2,
			MaxResponseHeaderBytes: 64 * 1024,
		},
		Timeout: totalRequestTimeout,
	}
}

// inspect sends one read-only GET for request and returns the redacted JSON body.
func (client *liteLLMClient) inspect(ctx context.Context, request invocation) ([]byte, error) {
	target := *client.origin
	target.Path = request.route.path
	target.RawQuery = request.query.Encode()

	httpRequest, err := http.NewRequestWithContext(ctx, http.MethodGet, target.String(), nil)
	if err != nil {
		return nil, errors.New("build LiteLLM request")
	}
	client.setInspectHeaders(httpRequest)
	response, err := client.http.Do(httpRequest)
	if err != nil {
		if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) {
			return nil, errors.New("LiteLLM request timed out or was cancelled")
		}
		return nil, errors.New("LiteLLM request failed")
	}
	defer response.Body.Close()
	if err := checkResponse(response); err != nil {
		return nil, err
	}
	payload, err := readBoundedPayload(response.Body)
	if err != nil {
		return nil, err
	}
	return redactPayload(payload, client.token)
}

// setInspectHeaders sets the Accept, Authorization and User-Agent headers on httpRequest.
func (client *liteLLMClient) setInspectHeaders(httpRequest *http.Request) {
	httpRequest.Header.Set("Accept", "application/json")
	httpRequest.Header.Set("Authorization", "Bearer "+client.token)
	httpRequest.Header.Set(
		"User-Agent",
		"cordana-litellmctl/0.3 (LiteLLM "+pinnedLiteLLMVersion+"; source "+pinnedLiteLLMSourceCommit+")",
	)
}

// checkResponse refuses redirects, non-2xx statuses and non-JSON content types.
func checkResponse(response *http.Response) error {
	if response.StatusCode >= http.StatusMultipleChoices && response.StatusCode < http.StatusBadRequest {
		return fmt.Errorf("LiteLLM redirect refused (HTTP %d)", response.StatusCode)
	}
	if response.StatusCode < http.StatusOK || response.StatusCode >= http.StatusMultipleChoices {
		return fmt.Errorf("LiteLLM returned HTTP %d", response.StatusCode)
	}
	return requireJSONContentType(response.Header.Get("Content-Type"))
}

// readBoundedPayload reads body up to maxResponseBytes and refuses anything longer.
func readBoundedPayload(body io.Reader) ([]byte, error) {
	payload, err := io.ReadAll(io.LimitReader(body, maxResponseBytes+1))
	if err != nil {
		return nil, errors.New("read LiteLLM response")
	}
	if int64(len(payload)) > maxResponseBytes {
		return nil, fmt.Errorf("LiteLLM response exceeds the %d-byte limit", maxResponseBytes)
	}
	return payload, nil
}

// redactPayload decodes payload, redacts secret and sensitive fields, and re-encodes it.
func redactPayload(payload []byte, secret string) ([]byte, error) {
	value, err := decodeJSON(payload)
	if err != nil {
		return nil, errors.New("LiteLLM returned invalid JSON")
	}
	return encodeRedactedValue(value, secret)
}

// encodeRedactedValue redacts a decoded object or array root and encodes it within the output limit.
func encodeRedactedValue(value any, secret string) ([]byte, error) {
	if !isCompositeJSON(value) {
		return nil, errors.New("LiteLLM returned an unsupported JSON root")
	}
	if err := redactJSON(value, secret); err != nil {
		return nil, errors.New("LiteLLM response too deeply nested or large")
	}
	encoded, err := json.Marshal(value)
	if err != nil {
		return nil, errors.New("encode redacted LiteLLM response")
	}
	if int64(len(encoded)) > maxResponseBytes {
		return nil, errors.New("redacted LiteLLM response exceeds the output limit")
	}
	return append(encoded, '\n'), nil
}

func requireJSONContentType(contentType string) error {
	mediaType, _, err := mime.ParseMediaType(contentType)
	if err != nil || (mediaType != "application/json" && !strings.HasSuffix(mediaType, "+json")) {
		return errors.New("LiteLLM returned a non-JSON content type")
	}
	return nil
}

func decodeJSON(payload []byte) (any, error) {
	decoder := json.NewDecoder(strings.NewReader(string(payload)))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		return nil, err
	}
	var trailing any
	if err := decoder.Decode(&trailing); !errors.Is(err, io.EOF) {
		return nil, errors.New("trailing JSON value")
	}
	return value, nil
}

// isCompositeJSON reports whether value is a decoded JSON object or array.
func isCompositeJSON(value any) bool {
	switch value.(type) {
	case map[string]any, []any:
		return true
	default:
		return false
	}
}

// redactJSON redacts value in place with an iterative walk bounded by maxRedactNodes.
func redactJSON(value any, secret string) error {
	if !isCompositeJSON(value) {
		return nil
	}
	walk := redactWalk{
		stack:   []any{value},
		visited: 1,
		secret:  secret,
	}
	for step := 0; step < maxRedactNodes; step++ {
		if len(walk.stack) == 0 {
			return nil
		}
		last := len(walk.stack) - 1
		current := walk.stack[last]
		walk.stack[last] = nil
		walk.stack = walk.stack[:last]
		if err := walk.stepContainer(current); err != nil {
			return err
		}
	}
	if len(walk.stack) > 0 {
		return errRedactNodeLimit
	}
	return nil
}

// pushNode counts one visited node, failing past maxRedactNodes, and queues it when descend is set.
func (walk *redactWalk) pushNode(child any, descend bool) error {
	walk.visited++
	if walk.visited > maxRedactNodes {
		return errRedactNodeLimit
	}
	if descend {
		walk.stack = append(walk.stack, child)
	}
	return nil
}

// stepContainer redacts the direct children of one object or array.
func (walk *redactWalk) stepContainer(current any) error {
	switch typed := current.(type) {
	case map[string]any:
		return walk.redactMap(typed)
	case []any:
		return walk.redactSlice(typed)
	default:
		return nil
	}
}

// redactMap redacts one object's values and renames keys holding the secret after the loop.
func (walk *redactWalk) redactMap(entries map[string]any) error {
	var renames []mapRename
	for key, child := range entries {
		nextValue, replaced, descend := redactEntryValue(key, child, walk.secret)
		if err := walk.pushNode(child, descend); err != nil {
			return err
		}
		if walk.secret != "" && strings.Contains(key, walk.secret) {
			renames = append(renames, mapRename{
				oldKey: key,
				newKey: strings.ReplaceAll(key, walk.secret, redactedValue),
				value:  nextValue,
			})
		} else if replaced {
			entries[key] = nextValue
		}
	}
	applyMapRenames(entries, renames)
	return nil
}

// redactSlice redacts secret-bearing strings in one array and queues nested containers.
func (walk *redactWalk) redactSlice(items []any) error {
	for index, child := range items {
		redacted, replaced := redactSecretString(child, walk.secret)
		descend := !replaced && isCompositeJSON(child)
		if err := walk.pushNode(child, descend); err != nil {
			return err
		}
		if replaced {
			items[index] = redacted
		}
	}
	return nil
}

// redactEntryValue returns the value for one object entry, whether it changed, and whether to descend into it.
func redactEntryValue(key string, child any, secret string) (any, bool, bool) {
	if sensitiveField(key) {
		return redactedValue, true, false
	}
	if redacted, ok := redactSecretString(child, secret); ok {
		return redacted, true, false
	}
	return child, false, isCompositeJSON(child)
}

// redactSecretString returns value with secret replaced when value is a string holding secret.
func redactSecretString(value any, secret string) (string, bool) {
	if secret == "" {
		return "", false
	}
	text, ok := value.(string)
	if !ok || !strings.Contains(text, secret) {
		return "", false
	}
	return strings.ReplaceAll(text, secret, redactedValue), true
}

// applyMapRenames removes every old key first, then writes each renamed key.
func applyMapRenames(target map[string]any, renames []mapRename) {
	for _, rename := range renames {
		delete(target, rename.oldKey)
	}
	for _, rename := range renames {
		target[rename.newKey] = rename.value
	}
}

func sensitiveField(key string) bool {
	normalized := strings.ToLower(strings.ReplaceAll(key, "-", "_"))
	for _, fragment := range []string{"authorization", "credential", "password", "secret"} {
		if strings.Contains(normalized, fragment) {
			return true
		}
	}
	exact := map[string]struct{}{
		"api_key": {}, "auth": {}, "authorization": {}, "auth_value": {},
		"credential": {}, "credentials": {}, "key": {}, "key_hash": {},
		"master_key": {}, "password": {}, "secret": {}, "token": {},
	}
	if _, ok := exact[normalized]; ok {
		return true
	}
	for _, suffix := range []string{"_key", "_token"} {
		if strings.HasSuffix(normalized, suffix) {
			return true
		}
	}
	return false
}
