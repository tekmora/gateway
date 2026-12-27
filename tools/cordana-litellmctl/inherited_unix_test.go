//go:build unix

package main

import (
	"fmt"
	"os"
	"syscall"
	"testing"
)

// The loader takes ownership of the inherited descriptor. Give it its own
// copy so the pipe finalizer cannot close an unrelated, reused descriptor.
func setInheritedToken(t *testing.T, value string) {
	t.Helper()
	reader, writer, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	_, writeErr := writer.WriteString(value + "\n")
	if err := writer.Close(); err != nil {
		t.Fatal(err)
	}
	if writeErr != nil {
		t.Fatal(writeErr)
	}
	fd, err := syscall.Dup(int(reader.Fd()))
	if err != nil {
		t.Fatal(err)
	}
	syscall.CloseOnExec(fd)
	t.Setenv("CORDANA_LITELLM_TOKEN_FILE", "")
	t.Setenv("CORDANA_LITELLM_TOKEN_FD", fmt.Sprint(fd))
}
