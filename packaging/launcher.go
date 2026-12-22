// Package main unpacks the platform-specific installer into a private directory.
package main

import (
	"embed"
	"fmt"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
)

//go:embed payload
var files embed.FS

var version = "dev"

func run() error {
	args := os.Args[1:]
	if len(args) == 1 && args[0] == "--version" {
		fmt.Println("grafana-htop", version, runtime.GOOS, runtime.GOARCH)
		return nil
	}
	if len(args) == 1 && (args[0] == "--help" || args[0] == "-h") {
		fmt.Println("grafana-htop [--no-start] [--version]")
		fmt.Println("Installs bundled components offline for the current user.")
		fmt.Println("--no-start  Install without starting services or enabling autostart.")
		return nil
	}
	// Only the fixed flag below may reach cmd.exe.
	if len(args) > 1 || (len(args) == 1 && args[0] != "--no-start") {
		return fmt.Errorf("unknown option; use --help")
	}
	// Use a user-writable executable filesystem even when /tmp is noexec.
	base := ""
	if runtime.GOOS == "linux" {
		home, err := os.UserHomeDir()
		if err != nil {
			return err
		}
		base = filepath.Join(home, ".local", "share", "htop-grafana")
		if err := os.MkdirAll(base, 0700); err != nil {
			return err
		}
	}
	fmt.Println("Extracting offline packages...")
	dir, err := os.MkdirTemp(base, "ght-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(dir)
	payload, err := fs.Sub(files, "payload")
	if err != nil {
		return err
	}
	if err = os.CopyFS(dir, payload); err != nil {
		return err
	}
	var cmd *exec.Cmd
	if runtime.GOOS == "windows" {
		shell := filepath.Join(os.Getenv("SystemRoot"), "System32", "cmd.exe")
		cmd = exec.Command(shell, "/d", "/c", "install.cmd")
	} else {
		cmd = exec.Command("/bin/bash", "./install.sh")
	}
	cmd.Dir = dir
	cmd.Env = append(os.Environ(), "GHT_OFFLINE=1")
	cmd.Args = append(cmd.Args, args...)
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	return cmd.Run()
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, "grafana-htop:", err)
		os.Exit(1)
	}
}
