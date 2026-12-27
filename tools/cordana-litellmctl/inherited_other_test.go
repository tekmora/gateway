//go:build !unix

package main

import "testing"

func setInheritedToken(t *testing.T, _ string) {
	t.Helper()
	t.Skip("inherited POSIX file descriptors require Unix")
}
