package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
)

func main() {
	os.Exit(run(context.Background(), os.Args[1:], os.Stdout, os.Stderr))
}

func run(ctx context.Context, args []string, stdout, stderr io.Writer) int {
	invocation, err := parseInvocation(args)
	if errors.Is(err, errHelp) {
		if _, writeErr := io.WriteString(stdout, usageText()); writeErr != nil {
			if _, writeErr := io.WriteString(stderr, "cordana-litellmctl: write help output\n"); writeErr != nil {
				return 1
			}
			return 1
		}
		return 0
	}
	if err != nil {
		if _, writeErr := fmt.Fprintf(stderr, "cordana-litellmctl: %s\n\n%s", err, usageText()); writeErr != nil {
			return 1
		}
		return 2
	}
	client, err := loadProductionClient()
	if err != nil {
		if _, writeErr := fmt.Fprintf(stderr, "cordana-litellmctl: %s\n", err); writeErr != nil {
			return 1
		}
		return 1
	}
	payload, err := client.inspect(ctx, invocation)
	if err != nil {
		if _, writeErr := fmt.Fprintf(stderr, "cordana-litellmctl: %s\n", err); writeErr != nil {
			return 1
		}
		return 1
	}
	if _, err := stdout.Write(payload); err != nil {
		if _, writeErr := io.WriteString(stderr, "cordana-litellmctl: write inspection result\n"); writeErr != nil {
			return 1
		}
		return 1
	}
	return 0
}
