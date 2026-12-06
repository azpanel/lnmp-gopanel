package main

import (
	"io"
	"os"
	"testing"

	"github.com/azpanel/lnmp-gopanel/internal/buildinfo"
)

func TestVersionWithoutConfiguration(t *testing.T) {
	args, stdout, version := os.Args, os.Stdout, buildinfo.Version
	t.Cleanup(func() { os.Args, os.Stdout, buildinfo.Version = args, stdout, version })
	reader, writer, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	defer writer.Close()
	os.Stdout = writer
	buildinfo.Version = "v1.2.3"
	// Missing config paths and running as root must not prevent version queries.
	os.Args = []string{"lnmp-gopanel", "--version", "--config", "/nonexistent/version-test.yaml"}
	if err := run(); err != nil {
		t.Fatal(err)
	}
	if err := writer.Close(); err != nil {
		t.Fatal(err)
	}
	output, err := io.ReadAll(reader)
	if err != nil {
		t.Fatal(err)
	}
	if string(output) != "v1.2.3\n" {
		t.Fatalf("version output = %q", output)
	}
}
