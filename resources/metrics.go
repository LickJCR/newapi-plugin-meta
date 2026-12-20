// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"crypto/tls"
	"net/http/httptrace"
	"sort"
	"sync"
	"time"
)

// Fixed-size, process-local millisecond samples. Never keep a request, URL,
// address or principal in monitoring. Only constant stage names are accepted.
type stageSamples struct {
	samples [128]int64
	count   uint64
}

func (p *playPool) elapsed(stage string, start time.Time) {
	if p == nil || start.IsZero() {
		return
	}
	value := time.Since(start).Microseconds()
	p.Lock()
	defer p.Unlock()
	if p.timings == nil {
		p.timings = make(map[string]*stageSamples)
	}
	v := p.timings[stage]
	if v == nil {
		v = &stageSamples{}
		p.timings[stage] = v
	}
	v.samples[v.count%128] = value
	v.count++
}
func (v *stageSamples) summary() dict {
	series := v.samples
	a := series[:min(v.count, 128)]
	sort.Slice(a, func(i, j int) bool { return a[i] < a[j] })
	ms := func(n int64) float64 { return float64(n) / 1000 }
	return dict{"count": v.count, "last": ms(v.samples[(v.count-1)%128]), "p50": ms(a[(len(a)-1)/2]), "p95": ms(a[(len(a)*95-1)/100]), "max": ms(a[len(a)-1])}
}

// Measure the SOCKS handshake through TLS start, not just the TCP dial.
func (p *playPool) trace(ctx context.Context, proxy bool) context.Context {
	if p == nil {
		return ctx
	}
	start := time.Now()
	var lock sync.Mutex
	var handshake time.Time
	return httptrace.WithClientTrace(ctx, &httptrace.ClientTrace{
		GotConn: func(c httptrace.GotConnInfo) {
			if c.Reused {
				p.count("origin_reuse", 1)
			}
		},
		TLSHandshakeStart: func() {
			lock.Lock()
			handshake = time.Now()
			lock.Unlock()
			if proxy {
				p.elapsed("proxy_connect", start)
			}
		},
		TLSHandshakeDone: func(_ tls.ConnectionState, _ error) {
			lock.Lock()
			t := handshake
			lock.Unlock()
			p.elapsed("tls", t)
		},
		GotFirstResponseByte: func() { p.elapsed("origin_ttfb", start) },
	})
}
