// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

const maxReplica = 32 << 20

var errClip = errors.New("unsupported or invalid video")

type clipInfo struct {
	Streams []struct {
		Codec         string `json:"codec_name"`
		Kind          string `json:"codec_type"`
		Width, Height int
		FPS           string `json:"avg_frame_rate"`
	}
	Format struct{ Duration string }
}

func (c clipInfo) valid() (float64, error) {
	d, e := strconv.ParseFloat(c.Format.Duration, 64)
	if e != nil || !(d > 0 && d <= 31) || len(c.Streams) < 1 || len(c.Streams) > 2 {
		return 0, errClip
	}
	video := 0
	for _, s := range c.Streams {
		if s.Kind == "audio" && s.Codec == "aac" {
			continue
		}
		n, z, ok := strings.Cut(s.FPS, "/")
		num, _ := strconv.ParseFloat(n, 64)
		den, _ := strconv.ParseFloat(z, 64)
		if s.Kind != "video" || s.Codec != "h264" || !ok || !(den > 0 && num/den >= 1 && num/den <= 30.1) || min(s.Width, s.Height) < 2 || max(s.Width, s.Height) > 1280 || min(s.Width, s.Height) > 720 {
			return 0, errClip
		}
		video++
	}
	if video != 1 {
		return 0, errClip
	}
	return d, nil
}

type encoder struct {
	ffmpeg, ffprobe string
	cpu, rss        int64
	duration        float64
	points          []seekPoint
	tuning          seekTuning
}

func (e *encoder) run(ctx context.Context, bin string, args ...string) ([]byte, error) {
	cmd := mediaCmd(ctx, bin, args)
	cmd.Env = []string{"LC_ALL=C"}
	cmd.WaitDelay = 2 * time.Second
	var out bytes.Buffer
	cmd.Stdout = &out
	err := cmd.Run()
	if p := cmd.ProcessState; p != nil {
		e.cpu += (p.UserTime() + p.SystemTime()).Milliseconds()
		if r, ok := p.SysUsage().(*syscall.Rusage); ok {
			e.rss = max(e.rss, rssKiB(r.Maxrss))
		}
	}
	if err != nil || len(out.Bytes()) > 65536 {
		return nil, errClip
	}
	return out.Bytes(), nil
}
func (e *encoder) probe(ctx context.Context, file string) (float64, error) {
	out, err := e.run(ctx, e.ffprobe, "-v", "error", "-max_alloc", "67108864", "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-show_entries", "format=duration:stream=codec_name,codec_type,width,height,avg_frame_rate", "-of", "json", file)
	var v clipInfo
	if err != nil || json.Unmarshal(out, &v) != nil {
		return 0, errClip
	}
	return v.valid()
}
func (e *encoder) encode(ctx context.Context, dir string, src []byte, quality int) (string, error) {
	w, err := os.MkdirTemp(dir, "work-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(w)
	in, out := filepath.Join(w, "in.mp4"), filepath.Join(w, "out.mp4")
	if err = os.WriteFile(in, src, 0600); err != nil {
		return "", err
	}
	d, err := e.probe(ctx, in)
	if err != nil {
		return "", err
	}
	rate := 2200
	filter := "scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1"
	if quality == 540 {
		rate = 1250
		filter = "scale=w='if(gte(iw,ih),min(960,iw),min(540,iw))':h='if(gte(iw,ih),min(540,ih),min(960,ih))':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
	}
	kb := func(x int) string { return strconv.Itoa(x) + "k" }
	args := []string{"-nostdin", "-hide_banner", "-v", "error", "-xerror", "-max_alloc", "67108864", "-threads", "1", "-filter_threads", "1", "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-i", in,
		"-map", "0:v:0", "-map", "0:a:0?", "-vf", filter, "-c:v", "libx264", "-threads:v", "1", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-b:v", kb(rate), "-maxrate", kb(rate * 6 / 5), "-bufsize", kb(rate * 2),
	}
	args = append(args, e.tuning.encodeArgs()...)
	args = append(args, "-movflags", "+faststart", "-map_metadata", "-1", "-map_chapters", "-1", "-c:a", "copy", "-t", "31", "-fs", "33554432", out)
	_, err = e.run(ctx, e.ffmpeg, args...)
	if err != nil {
		return "", err
	}
	actual, err := e.probe(ctx, out)
	if err != nil || math.Abs(d-actual) > .15 {
		return "", errClip
	}
	st, err := os.Stat(out)
	if err != nil || st.Size() <= 0 || st.Size() > maxReplica {
		return "", errClip
	}
	e.duration = actual
	e.points = e.index(ctx, out, st.Size())
	final := filepath.Join(dir, fmt.Sprintf("part-%s", filepath.Base(w)))
	return final, os.Rename(out, final)
}
