// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"golang.org/x/sys/unix"
	"os"
	"os/exec"
)

func rssKiB(n int64) int64 { return n }
func mediaCmd(ctx context.Context, bin string, args []string) *exec.Cmd {
	if bin != "/ffmpeg" && bin != "/ffprobe" {
		return exec.CommandContext(ctx, bin, args...)
	}
	return exec.CommandContext(ctx, "/proc/self/exe", append([]string{"media-child", bin}, args...)...)
}

// Only the isolated subprocess changes its own scheduling and hard limits.
func init() {
	if len(os.Args) < 3 || os.Args[1] != "media-child" {
		return
	}
	bin := os.Args[2]
	if bin != "/ffmpeg" && bin != "/ffprobe" {
		os.Exit(125)
	}
	for id, n := range map[int]uint64{unix.RLIMIT_CPU: 45, unix.RLIMIT_FSIZE: maxReplica, unix.RLIMIT_CORE: 0, unix.RLIMIT_AS: 512 << 20} {
		if unix.Setrlimit(id, &unix.Rlimit{Cur: n, Max: n}) != nil {
			os.Exit(125)
		}
	}
	unix.Setpriority(unix.PRIO_PROCESS, 0, 12)
	var allowed unix.CPUSet
	if unix.SchedGetaffinity(0, &allowed) == nil {
		for cpu := 0; cpu < 1024; cpu++ {
			if allowed.IsSet(cpu) {
				var one unix.CPUSet
				one.Set(cpu)
				unix.SchedSetaffinity(0, &one)
				break
			}
		}
	}
	unix.Exec(bin, os.Args[2:], []string{"LC_ALL=C"})
	os.Exit(125)
}
