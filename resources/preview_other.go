//go:build !linux

// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"os/exec"
)

func rssKiB(n int64) int64 { return n / 1024 }
func mediaCmd(ctx context.Context, bin string, args []string) *exec.Cmd {
	return exec.CommandContext(ctx, bin, args...)
}
