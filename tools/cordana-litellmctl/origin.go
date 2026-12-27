package main

import (
	"errors"
	"fmt"
	"os"
	"strings"
)

const maxOriginBytes int64 = 2 * 1024

var originSpec = protectedFileSpec{
	label:    "origin",
	maxBytes: maxOriginBytes,
}

func validateConfigSources() error {
	if os.Getenv("CORDANA_LITELLM_ORIGIN") != "" {
		return errors.New("CORDANA_LITELLM_ORIGIN is not supported; configure the trusted origin file")
	}
	originFile := os.Getenv("CORDANA_LITELLM_ORIGIN_FILE")
	tokenFD := os.Getenv("CORDANA_LITELLM_TOKEN_FD")
	tokenFile := os.Getenv("CORDANA_LITELLM_TOKEN_FILE")
	if tokenFD != "" && tokenFile != "" {
		return errors.New("set only one of CORDANA_LITELLM_TOKEN_FD and CORDANA_LITELLM_TOKEN_FILE")
	}
	hasOriginFile := originFile != ""
	hasLauncherToken := tokenFD != "" || tokenFile != ""
	if hasOriginFile != hasLauncherToken {
		return errors.New("CORDANA_LITELLM_ORIGIN_FILE must be paired with CORDANA_LITELLM_TOKEN_FILE or CORDANA_LITELLM_TOKEN_FD")
	}
	return nil
}

func loadOrigin() (string, error) {
	if os.Getenv("CORDANA_LITELLM_ORIGIN") != "" {
		return "", errors.New("CORDANA_LITELLM_ORIGIN is not supported; configure the trusted origin file")
	}
	filePath := os.Getenv("CORDANA_LITELLM_ORIGIN_FILE")
	if filePath != "" && strings.TrimSpace(filePath) == "" {
		return "", errors.New("CORDANA_LITELLM_ORIGIN_FILE must not be blank")
	}
	if filePath == "" {
		defaultPath, err := defaultConfigFilePath("origin")
		if err != nil {
			return "", err
		}
		filePath = defaultPath
	}
	rawOrigin, err := readOriginFile(filePath)
	if err != nil {
		return "", err
	}
	parsed, err := validateOrigin(rawOrigin, false)
	if err != nil {
		return "", err
	}
	return parsed.String(), nil
}

func readOriginFile(path string) (string, error) {
	return readProtectedFile(path, originSpec)
}

func loadProductionClient() (*liteLLMClient, error) {
	if err := validateConfigSources(); err != nil {
		return nil, fmt.Errorf("configuration error: %w", err)
	}
	origin, err := loadOrigin()
	if err != nil {
		return nil, fmt.Errorf("origin unavailable: %w", err)
	}
	token, err := loadCredential()
	if err != nil {
		return nil, fmt.Errorf("credential unavailable: %w", err)
	}
	client, err := newProductionClient(origin, token)
	if err != nil {
		return nil, errors.New("initialize the trusted LiteLLM client")
	}
	return client, nil
}
