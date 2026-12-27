package main

import (
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"unicode"
)

const maxCredentialBytes int64 = 8 * 1024

type protectedFileSpec struct {
	label    string
	maxBytes int64
}

var credentialSpec = protectedFileSpec{
	label:    "credential",
	maxBytes: maxCredentialBytes,
}

func defaultConfigFilePath(name string) (string, error) {
	configDir, err := os.UserConfigDir()
	if err != nil {
		return "", errors.New("locate the user configuration directory")
	}
	return filepath.Join(configDir, "cordana", "litellm", name), nil
}

func loadCredential() (string, error) {
	fdText := os.Getenv("CORDANA_LITELLM_TOKEN_FD")
	filePath := os.Getenv("CORDANA_LITELLM_TOKEN_FILE")
	if fdText != "" && filePath != "" {
		return "", errors.New("set only one of CORDANA_LITELLM_TOKEN_FD and CORDANA_LITELLM_TOKEN_FILE")
	}
	if filePath != "" && strings.TrimSpace(filePath) == "" {
		return "", errors.New("CORDANA_LITELLM_TOKEN_FILE must not be blank")
	}
	if fdText != "" {
		return loadCredentialFromFD(fdText)
	}
	if filePath == "" {
		defaultPath, err := defaultConfigFilePath("read-token")
		if err != nil {
			return "", err
		}
		filePath = defaultPath
	}
	return readCredentialFile(filePath)
}

func loadCredentialFromFD(fdText string) (string, error) {
	fd, err := strconv.Atoi(fdText)
	if err != nil || fd < 3 || fd > 1024 {
		return "", errors.New("CORDANA_LITELLM_TOKEN_FD must name an inherited descriptor from 3 through 1024")
	}
	file := os.NewFile(uintptr(fd), "cordana-litellm-read-token")
	if file == nil {
		return "", errors.New("credential descriptor is unavailable")
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil {
		return "", errors.New("inspect credential descriptor")
	}
	if info.Mode().IsRegular() && info.Mode().Perm()&0o077 != 0 {
		return "", errors.New("credential descriptor references a file with group or other permissions")
	}
	return readCredential(file)
}

func readCredentialFile(path string) (string, error) {
	return readProtectedFile(path, credentialSpec)
}

func readCredential(reader io.Reader) (string, error) {
	return readBoundedSingleToken(reader, credentialSpec)
}

func readProtectedFile(path string, spec protectedFileSpec) (string, error) {
	cleanPath := filepath.Clean(path)
	before, err := checkProtectedPath(cleanPath, spec)
	if err != nil {
		return "", err
	}
	file, err := os.Open(cleanPath) // #nosec G703,G304 -- cleanPath cleaned via filepath.Clean; source administrator/launcher file env or user config
	if err != nil {
		return "", fmt.Errorf("open %s file: %w", spec.label, err)
	}
	defer file.Close()
	after, err := file.Stat()
	if err != nil {
		return "", fmt.Errorf("inspect %s file", spec.label)
	}
	if !os.SameFile(before, after) || !after.Mode().IsRegular() || after.Mode().Perm()&0o077 != 0 {
		return "", fmt.Errorf("%s file changed or became unsafe while opening", spec.label)
	}
	return readBoundedSingleToken(file, spec)
}

func checkProtectedPath(cleanPath string, spec protectedFileSpec) (os.FileInfo, error) {
	before, err := os.Lstat(cleanPath) // #nosec G703 -- cleanPath cleaned via filepath.Clean; source administrator/launcher file env or user config
	if err != nil {
		return nil, fmt.Errorf("open %s file: %w", spec.label, err)
	}
	if before.Mode()&os.ModeSymlink != 0 || !before.Mode().IsRegular() {
		return nil, fmt.Errorf("%s path must be a regular file, not a symlink", spec.label)
	}
	if before.Mode().Perm()&0o077 != 0 {
		return nil, fmt.Errorf("%s file must not grant group or other permissions", spec.label)
	}
	if before.Size() > spec.maxBytes {
		return nil, fmt.Errorf("%s file exceeds the size limit", spec.label)
	}
	return before, nil
}

func readBoundedSingleToken(reader io.Reader, spec protectedFileSpec) (string, error) {
	payload, err := io.ReadAll(io.LimitReader(reader, spec.maxBytes+1))
	if err != nil {
		return "", fmt.Errorf("read %s", spec.label)
	}
	if int64(len(payload)) > spec.maxBytes {
		return "", fmt.Errorf("%s exceeds the size limit", spec.label)
	}
	value := strings.TrimSpace(string(payload))
	if value == "" {
		return "", fmt.Errorf("%s is empty", spec.label)
	}
	for _, character := range value {
		if unicode.IsSpace(character) || unicode.IsControl(character) {
			return "", fmt.Errorf("%s contains whitespace or control characters", spec.label)
		}
	}
	return value, nil
}
