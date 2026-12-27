package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestCredentialFileRequiresOwnerOnlyPermissions(t *testing.T) {
	t.Parallel()

	path := filepath.Join(t.TempDir(), "token")
	if err := os.WriteFile(path, []byte("protected-test-token\n"), 0o600); err != nil {
		t.Fatalf("WriteFile() error = %v", err)
	}
	token, err := readCredentialFile(path)
	if err != nil {
		t.Fatalf("readCredentialFile() error = %v", err)
	}
	if token != "protected-test-token" {
		t.Fatalf("token = %q, want protected-test-token", token)
	}
	if err := os.Chmod(path, 0o640); err != nil {
		t.Fatalf("Chmod() error = %v", err)
	}
	_, err = readCredentialFile(path)
	if err == nil || !strings.Contains(err.Error(), "group or other") {
		t.Fatalf("readCredentialFile() error = %v, want permission failure", err)
	}
}

func TestLoadCredentialFromInheritedDescriptor(t *testing.T) {
	setInheritedToken(t, "descriptor-test-token")

	token, err := loadCredential()
	if err != nil {
		t.Fatalf("loadCredential() error = %v", err)
	}
	if token != "descriptor-test-token" {
		t.Fatalf("token = %q, want descriptor-test-token", token)
	}
}

func TestCredentialFileRejectsSymlink(t *testing.T) {
	t.Parallel()

	directory := t.TempDir()
	target := filepath.Join(directory, "target")
	link := filepath.Join(directory, "link")
	if err := os.WriteFile(target, []byte("test-token"), 0o600); err != nil {
		t.Fatalf("WriteFile() error = %v", err)
	}
	if err := os.Symlink(target, link); err != nil {
		t.Fatalf("Symlink() error = %v", err)
	}
	_, err := readCredentialFile(link)
	if err == nil || !strings.Contains(err.Error(), "not a symlink") {
		t.Fatalf("readCredentialFile() error = %v, want symlink failure", err)
	}
}

func TestReadCredentialRejectsEmptyWhitespaceControlAndOversizedInput(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name  string
		input string
		want  string
	}{
		{name: "empty", input: " \t\n ", want: "credential is empty"},
		{name: "internal space", input: "part1 part2", want: "whitespace or control characters"},
		{name: "internal newline", input: "part1\npart2", want: "whitespace or control characters"},
		{name: "control char", input: "part1\x00part2", want: "whitespace or control characters"},
		{name: "oversized", input: strings.Repeat("t", int(maxCredentialBytes)+1), want: "exceeds the size limit"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			_, err := readCredential(strings.NewReader(tc.input))
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("readCredential(%s) error = %v, want containing %q", tc.name, err, tc.want)
			}
		})
	}
}

func TestLoadCredentialRejectsConflictingBlankAndOutOfBoundsSources(t *testing.T) {
	t.Setenv("XDG_CONFIG_HOME", t.TempDir())
	t.Setenv("CORDANA_LITELLM_TOKEN_FD", "3")
	t.Setenv("CORDANA_LITELLM_TOKEN_FILE", "/nonexistent/token")
	if _, err := loadCredential(); err == nil || !strings.Contains(err.Error(), "set only one") {
		t.Fatalf("loadCredential(both set) error = %v, want mutual-exclusion error", err)
	}

	t.Setenv("CORDANA_LITELLM_TOKEN_FD", "")
	t.Setenv("CORDANA_LITELLM_TOKEN_FILE", "   ")
	if _, err := loadCredential(); err == nil || !strings.Contains(err.Error(), "must not be blank") {
		t.Fatalf("loadCredential(blank file) error = %v, want blank path error", err)
	}

	t.Setenv("CORDANA_LITELLM_TOKEN_FILE", "")
	for _, badFD := range []string{"2", "1025", "not-a-number"} {
		t.Setenv("CORDANA_LITELLM_TOKEN_FD", badFD)
		if _, err := loadCredential(); err == nil || !strings.Contains(err.Error(), "3 through 1024") {
			t.Fatalf("loadCredential(FD=%q) error = %v, want descriptor range error", badFD, err)
		}
	}
}
