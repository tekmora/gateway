package main

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func clearConfigEnv(t *testing.T) {
	t.Helper()
	t.Setenv("CORDANA_LITELLM_ORIGIN", "")
	t.Setenv("CORDANA_LITELLM_ORIGIN_FILE", "")
	t.Setenv("CORDANA_LITELLM_TOKEN_FILE", "")
	t.Setenv("CORDANA_LITELLM_TOKEN_FD", "")
}

func writeProtectedTestFile(t *testing.T, path, content string, mode os.FileMode) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		t.Fatalf("MkdirAll() error = %v", err)
	}
	if err := os.WriteFile(path, []byte(content), mode); err != nil {
		t.Fatalf("WriteFile() error = %v", err)
	}
}

func TestDefaultOmissionFailsClosedWithoutFallback(t *testing.T) {
	clearConfigEnv(t)
	xdgDir := t.TempDir()
	t.Setenv("XDG_CONFIG_HOME", xdgDir)
	tokenPath := filepath.Join(xdgDir, "cordana", "litellm", "read-token")
	writeProtectedTestFile(t, tokenPath, "present-test-token\n", 0o600)

	if _, err := loadOrigin(); err == nil {
		t.Fatal("loadOrigin() succeeded without origin file, want explicit configuration error")
	}
	if _, err := loadProductionClient(); err == nil || !strings.Contains(err.Error(), "origin unavailable") {
		t.Fatalf("loadProductionClient() error = %v, want origin unavailable", err)
	}

	var stdout, stderr bytes.Buffer
	code := run(context.Background(), []string{"inspect", "models"}, &stdout, &stderr)
	if code != 1 || stdout.Len() != 0 || !strings.Contains(stderr.String(), "origin unavailable") {
		t.Fatalf("run() = %d, stdout=%q, stderr=%q; want exit 1 with origin unavailable", code, stdout.String(), stderr.String())
	}
}

func TestLoadProductionClientFromXDGConfigBindsConfiguredOrigin(t *testing.T) {
	clearConfigEnv(t)
	xdgDir := t.TempDir()
	t.Setenv("XDG_CONFIG_HOME", xdgDir)
	baseDir := filepath.Join(xdgDir, "cordana", "litellm")
	writeProtectedTestFile(t, filepath.Join(baseDir, "origin"), "https://litellm.example.com:8443/\n", 0o600)
	writeProtectedTestFile(t, filepath.Join(baseDir, "read-token"), "xdg-test-token\n", 0o600)

	origin, err := loadOrigin()
	if err != nil {
		t.Fatalf("loadOrigin() error = %v", err)
	}
	if origin != "https://litellm.example.com:8443" {
		t.Fatalf("origin = %q, want https://litellm.example.com:8443", origin)
	}
	client, err := loadProductionClient()
	if err != nil {
		t.Fatalf("loadProductionClient() error = %v", err)
	}
	if got := client.origin.String(); got != "https://litellm.example.com:8443" {
		t.Fatalf("client.origin = %q, want https://litellm.example.com:8443", got)
	}
}

func TestLoadProductionClientFromPairedLauncherFilesAndFD(t *testing.T) {
	clearConfigEnv(t)
	t.Setenv("XDG_CONFIG_HOME", t.TempDir())
	launcherDir := t.TempDir()
	originFile := filepath.Join(launcherDir, "origin")
	tokenFile := filepath.Join(launcherDir, "token")
	writeProtectedTestFile(t, originFile, "https://gateway.example.org\n", 0o600)
	writeProtectedTestFile(t, tokenFile, "launcher-file-token\n", 0o600)

	t.Setenv("CORDANA_LITELLM_ORIGIN_FILE", originFile)
	t.Setenv("CORDANA_LITELLM_TOKEN_FILE", tokenFile)
	client, err := loadProductionClient()
	if err != nil || client.origin.String() != "https://gateway.example.org" {
		t.Fatalf("loadProductionClient(file pair) = (%v, %v), want https://gateway.example.org", client, err)
	}

	setInheritedToken(t, "launcher-fd-token")
	client, err = loadProductionClient()
	if err != nil || client.token != "launcher-fd-token" {
		t.Fatalf("loadProductionClient(fd pair) = (%v, %v), want launcher-fd-token", client, err)
	}
}

func TestExplicitOriginFileDoesNotFallBackToXDGConfig(t *testing.T) {
	clearConfigEnv(t)
	xdgDir := t.TempDir()
	t.Setenv("XDG_CONFIG_HOME", xdgDir)
	baseDir := filepath.Join(xdgDir, "cordana", "litellm")
	writeProtectedTestFile(t, filepath.Join(baseDir, "origin"), "https://litellm.example.com\n", 0o600)
	tokenFile := filepath.Join(t.TempDir(), "token")
	writeProtectedTestFile(t, tokenFile, "paired-token\n", 0o600)

	t.Setenv("CORDANA_LITELLM_ORIGIN_FILE", filepath.Join(t.TempDir(), "missing-origin"))
	t.Setenv("CORDANA_LITELLM_TOKEN_FILE", tokenFile)
	if _, err := loadProductionClient(); err == nil || !strings.Contains(err.Error(), "origin unavailable") {
		t.Fatalf("loadProductionClient() error = %v, want missing explicit origin failure without fallback", err)
	}
}

func TestConfigSourcePairingAndDirectOriginEnvRejected(t *testing.T) {
	clearConfigEnv(t)
	dir := t.TempDir()
	t.Setenv("XDG_CONFIG_HOME", dir)
	originFile := filepath.Join(dir, "origin")
	tokenFile := filepath.Join(dir, "token")
	writeProtectedTestFile(t, originFile, "https://litellm.example.com\n", 0o600)
	writeProtectedTestFile(t, tokenFile, "pairing-test-token\n", 0o600)

	t.Setenv("CORDANA_LITELLM_ORIGIN", "https://litellm.example.com")
	if err := validateConfigSources(); err == nil || !strings.Contains(err.Error(), "CORDANA_LITELLM_ORIGIN is not supported") {
		t.Fatalf("validateConfigSources(ORIGIN env) error = %v, want unsupported env error", err)
	}

	clearConfigEnv(t)
	t.Setenv("CORDANA_LITELLM_ORIGIN_FILE", originFile)
	if err := validateConfigSources(); err == nil || !strings.Contains(err.Error(), "must be paired") {
		t.Fatalf("validateConfigSources(unpaired origin) error = %v, want pairing error", err)
	}

	clearConfigEnv(t)
	t.Setenv("CORDANA_LITELLM_TOKEN_FILE", tokenFile)
	if err := validateConfigSources(); err == nil || !strings.Contains(err.Error(), "must be paired") {
		t.Fatalf("validateConfigSources(unpaired token) error = %v, want pairing error", err)
	}
}

func TestBlankOriginFileEnvRejected(t *testing.T) {
	clearConfigEnv(t)
	t.Setenv("XDG_CONFIG_HOME", t.TempDir())
	t.Setenv("CORDANA_LITELLM_ORIGIN_FILE", "   ")
	if _, err := loadOrigin(); err == nil || !strings.Contains(err.Error(), "must not be blank") {
		t.Fatalf("loadOrigin(blank env) error = %v, want blank path error", err)
	}
}

func TestOriginFileEnforcesPermissionsSymlinkAndSizeBounds(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	originPath := filepath.Join(dir, "origin")
	writeProtectedTestFile(t, originPath, "https://litellm.example.com\n", 0o600)
	got, err := readOriginFile(originPath)
	if err != nil || got != "https://litellm.example.com" {
		t.Fatalf("readOriginFile() = (%q, %v), want https://litellm.example.com", got, err)
	}
	if err := os.Chmod(originPath, 0o644); err != nil {
		t.Fatalf("Chmod() error = %v", err)
	}
	if _, err := readOriginFile(originPath); err == nil || !strings.Contains(err.Error(), "group or other") {
		t.Fatalf("readOriginFile(0644) error = %v, want permission failure", err)
	}

	linkPath := filepath.Join(dir, "origin-link")
	if err := os.Chmod(originPath, 0o600); err != nil {
		t.Fatalf("Chmod() error = %v", err)
	}
	if err := os.Symlink(originPath, linkPath); err != nil {
		t.Fatalf("Symlink() error = %v", err)
	}
	if _, err := readOriginFile(linkPath); err == nil || !strings.Contains(err.Error(), "not a symlink") {
		t.Fatalf("readOriginFile(symlink) error = %v, want symlink failure", err)
	}

	oversized := filepath.Join(dir, "oversized")
	writeProtectedTestFile(t, oversized, "https://"+strings.Repeat("a", int(maxOriginBytes))+".example.com", 0o600)
	if _, err := readOriginFile(oversized); err == nil || !strings.Contains(err.Error(), "exceeds the size limit") {
		t.Fatalf("readOriginFile(oversized) error = %v, want size limit failure", err)
	}
}

func TestOriginFileRejectsMultilineAndDoesNotDiscloseMisplacedSecret(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	multiline := filepath.Join(dir, "multiline")
	writeProtectedTestFile(t, multiline, "https://litellm.example.com\nhttps://other.example.net\n", 0o600)
	if _, err := readOriginFile(multiline); err == nil || !strings.Contains(err.Error(), "whitespace or control characters") {
		t.Fatalf("readOriginFile(multiline) error = %v, want whitespace rejection", err)
	}

	misplacedSecret := strings.Repeat("x", 32)
	invalidOriginPath := filepath.Join(dir, "misplaced")
	writeProtectedTestFile(t, invalidOriginPath, misplacedSecret+"\n", 0o600)
	raw, err := readOriginFile(invalidOriginPath)
	if err != nil {
		t.Fatalf("readOriginFile() error = %v", err)
	}
	_, err = validateOrigin(raw, false)
	if err == nil || strings.Contains(err.Error(), misplacedSecret) {
		t.Fatalf("validateOrigin(misplacedSecret) error = %v, want non-disclosing invalid origin", err)
	}
}

func TestValidateOriginAcceptsValidHTTPSAndBoundaryPorts(t *testing.T) {
	t.Parallel()

	cases := map[string]string{
		"https://litellm.example.com":       "https://litellm.example.com",
		"https://litellm.example.com/":      "https://litellm.example.com",
		"https://litellm.example.com:1":     "https://litellm.example.com:1",
		"https://litellm.example.com:443":   "https://litellm.example.com:443",
		"https://litellm.example.com:65535": "https://litellm.example.com:65535",
		"https://[2001:db8::1]:8443/":       "https://[2001:db8::1]:8443",
		"https://192.0.2.10:8443":           "https://192.0.2.10:8443",
	}
	for input, want := range cases {
		parsed, err := validateOrigin(input, false)
		if err != nil || parsed.String() != want {
			t.Fatalf("validateOrigin(%q) = (%v, %v), want %q", input, parsed, err, want)
		}
	}
}

func TestValidateOriginRejectsInvalidAndUnsafeOrigins(t *testing.T) {
	t.Parallel()

	invalid := []struct {
		origin string
		want   string
	}{
		{origin: "", want: "invalid LiteLLM origin"},
		{origin: " https://litellm.example.com", want: "invalid LiteLLM origin"},
		{origin: "litellm.example.com", want: "invalid LiteLLM origin"},
		{origin: "//litellm.example.com", want: "HTTPS"},
		{origin: "https:litellm.example.com", want: "invalid LiteLLM origin"},
		{origin: "http://litellm.example.com", want: "HTTPS"},
		{origin: "http://localhost:4000", want: "HTTPS"},
		{origin: "http://127.0.0.1:4000", want: "HTTPS"},
		{origin: "http://[::1]:4000", want: "HTTPS"},
		{origin: "wss://litellm.example.com", want: "HTTPS"},
		{origin: "https://litellm.example.com/v1", want: "must not contain a path"},
		{origin: "https://litellm.example.com//", want: "must not contain a path"},
		{origin: "https://litellm.example.com/%2f", want: "must not contain a path"},
		{origin: "https://litellm.example.com?x=1", want: "invalid LiteLLM origin"},
		{origin: "https://litellm.example.com?", want: "invalid LiteLLM origin"},
		{origin: "https://litellm.example.com#frag", want: "invalid LiteLLM origin"},
		{origin: "https://litellm.example.com#", want: "invalid LiteLLM origin"},
		{origin: "https://user:pass@litellm.example.com", want: "invalid LiteLLM origin"},
		{origin: "https://@litellm.example.com", want: "invalid LiteLLM origin"},
		{origin: `https://litellm.example.com\evil`, want: "invalid LiteLLM origin"},
		{origin: "https://", want: "invalid LiteLLM origin"},
		{origin: "https://:443", want: "invalid LiteLLM origin"},
		{origin: "https://litellm.example.com:", want: "invalid LiteLLM origin"},
		{origin: "https://litellm.example.com:0", want: "invalid LiteLLM origin"},
		{origin: "https://litellm.example.com:65536", want: "invalid LiteLLM origin"},
		{origin: "https://litellm.example.com:+443", want: "invalid LiteLLM origin"},
		{origin: "https://litellm.example.com:0443", want: "invalid LiteLLM origin"},
		{origin: "https://.example.com", want: "invalid LiteLLM origin"},
		{origin: "https://litellm.example.com.", want: "invalid LiteLLM origin"},
		{origin: "https://a..b.example.com", want: "invalid LiteLLM origin"},
		{origin: "https://-bad.example.com", want: "invalid LiteLLM origin"},
		{origin: "https://999.999.999.999", want: "invalid LiteLLM origin"},
		{origin: "https://127.1", want: "invalid LiteLLM origin"},
		{origin: "https://[fe80::1%25eth0]:443", want: "invalid LiteLLM origin"},
	}
	for _, tc := range invalid {
		if _, err := newProductionClient(tc.origin, "valid-test-token"); err == nil || !strings.Contains(err.Error(), tc.want) {
			t.Fatalf("newProductionClient(%q) error = %v, want containing %q", tc.origin, err, tc.want)
		}
	}
}

func TestRunHelpAndCLIOriginFlagRejectionWithoutConfig(t *testing.T) {
	clearConfigEnv(t)
	t.Setenv("XDG_CONFIG_HOME", t.TempDir())

	var stdout, stderr bytes.Buffer
	if code := run(context.Background(), []string{"--help"}, &stdout, &stderr); code != 0 {
		t.Fatalf("run(--help) = %d, stderr=%q, want 0", code, stderr.String())
	}
	if !strings.Contains(stdout.String(), "CORDANA_LITELLM_ORIGIN_FILE") {
		t.Fatalf("help output missing origin configuration guidance: %s", stdout.String())
	}

	stdout.Reset()
	stderr.Reset()
	code := run(context.Background(), []string{"inspect", "models", "--origin", "https://litellm.example.com"}, &stdout, &stderr)
	if code != 2 || !strings.Contains(stderr.String(), "is not allowed") {
		t.Fatalf("run(--origin) = %d, stderr=%q, want exit 2 option rejection", code, stderr.String())
	}
}
