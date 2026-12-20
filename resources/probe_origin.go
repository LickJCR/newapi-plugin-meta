// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// This transport is deliberately separate from the New API client. Never
// copy client headers, use environmental proxies, follow redirects or log a URL.
const metaOrigin = "https://api.meta.ai/v1/videos/"
const probeDirectory = "/run/meta-probes"

type probeOrigin struct {
	pool        *playPool
	viaProxy    bool
	retired     atomic.Bool
	fingerprint [32]byte
	fastOnce    sync.Once
	fast        *http.Transport
	transport   *http.Transport
	folder      string
}

type probeConn struct {
	net.Conn
	pool *playPool
}

func (v probeConn) Read(b []byte) (int, error) {
	n, err := v.Conn.Read(b)
	if n > 0 {
		v.pool.count("probe_transport_bytes", int64(n))
	}
	return n, err
}

// Allow only the official API and specific CDN suffixes. Resolve once and dial
// the checked IP directly. TLS still verifies the original DNS name.
func mediaHost(name string) bool {
	return domain.MatchString(name) && len(name) <= 253 &&
		(strings.HasSuffix(name, ".fbcdn.net") || strings.HasSuffix(name, ".fbsbx.com"))
}
func publicMediaIP(ip netip.Addr) bool {
	ip = ip.Unmap()
	if !ip.IsGlobalUnicast() || ip.IsPrivate() || ip.Zone() != "" {
		return false
	}
	if ip.Is6() {
		return netip.MustParsePrefix("2000::/3").Contains(ip) && !netip.MustParsePrefix("2001:db8::/32").Contains(ip)
	}
	for _, block := range []string{"0.0.0.0/8", "100.64.0.0/10", "192.0.0.0/24", "192.0.2.0/24", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "240.0.0.0/4"} {
		if netip.MustParsePrefix(block).Contains(ip) {
			return false
		}
	}
	return true
}

func newProbeOrigin(p *playPool, mode string) (*probeOrigin, error) {
	return makeOrigin(p, mode, nil)
}
func (o *probeOrigin) close() {
	o.retired.Store(true)
	o.transport.CloseIdleConnections()
	o.fastOnce.Do(func() {})
	if o.fast != nil {
		o.fast.CloseIdleConnections()
	}
}

func makeOrigin(p *playPool, mode string, proxy *url.URL) (*probeOrigin, error) {
	if mode != "ipv6" && mode != "direct" {
		return nil, errors.New("invalid META_PROBE_ORIGIN")
	}
	transport := &http.Transport{
		TLSClientConfig: &tls.Config{MinVersion: tls.VersionTLS12}, ForceAttemptHTTP2: true,
		HTTP2:              &http.HTTP2Config{MaxReceiveBufferPerStream: 32 << 10},
		DisableCompression: true, MaxIdleConns: 4, MaxConnsPerHost: 4, IdleConnTimeout: 30 * time.Second,
		ResponseHeaderTimeout: 12 * time.Second, TLSHandshakeTimeout: 6 * time.Second, MaxResponseHeaderBytes: 32 << 10,
	}
	if proxy != nil {
		transport.Proxy = http.ProxyURL(proxy)
	}
	transport.DialContext = func(ctx context.Context, network, addr string) (net.Conn, error) {
		host, port, e := net.SplitHostPort(addr)
		if e != nil || (proxy != nil && addr != proxy.Host) || (proxy == nil && (port != "443" || (host != "api.meta.ai" && !mediaHost(host)))) {
			return nil, errors.New("unsafe probe target")
		}
		ctx, cancel := context.WithTimeout(ctx, 6*time.Second)
		defer cancel()
		family := "ip"
		if mode == "ipv6" {
			family = "ip6"
		}
		ips, e := net.DefaultResolver.LookupNetIP(ctx, family, host)
		if e != nil {
			return nil, errors.New("probe lookup failed")
		}
		d := net.Dialer{Timeout: 2500 * time.Millisecond}
		for _, ip := range ips {
			if !publicMediaIP(ip) || (mode == "ipv6" && !ip.Is6()) {
				continue
			}
			conn, e := d.DialContext(ctx, "tcp", net.JoinHostPort(ip.String(), port))
			if e == nil {
				return probeConn{conn, p}, nil
			}
			if proxy != nil && errors.Is(e, context.DeadlineExceeded) {
				return nil, context.DeadlineExceeded
			}
		}
		return nil, errors.New("no reachable public origin")
	}
	return &probeOrigin{pool: p, transport: transport, viaProxy: proxy != nil, folder: probeDirectory}, nil
}

func (o *probeOrigin) credential(channel int64) string {
	if channel <= 0 {
		return ""
	}
	return readCredential(filepath.Join(o.folder, fmt.Sprintf("channel-%d.key", channel)))
}
func readCredential(file string) string {
	st, e := os.Lstat(file)
	if e != nil || !st.Mode().IsRegular() || (st.Mode().Perm() != 0400 && st.Mode().Perm() != 0440) || st.Size() > 4096 {
		return ""
	}
	f, e := os.Open(file)
	if e != nil {
		return ""
	}
	defer f.Close()
	got, e := f.Stat()
	if e != nil || !os.SameFile(st, got) {
		return ""
	}
	raw, e := bounded(f, 4096)
	if e != nil {
		return ""
	}
	defer clear(raw)
	key := strings.TrimSpace(string(raw))
	if len(key) < 12 {
		return ""
	}
	for _, c := range key {
		if c < 33 || c > 126 {
			return ""
		}
	}
	return key
}

var officialFile = regexp.MustCompile(`^(video_[A-Za-z0-9_-]{1,240})\.mp4$`)

func videoName(h http.Header) string {
	if len(h.Values("Content-Disposition")) != 1 {
		return ""
	}
	_, pars, err := mime.ParseMediaType(h.Get("Content-Disposition"))
	if err != nil {
		return ""
	}
	m := officialFile.FindStringSubmatch(pars["filename"])
	if len(m) != 2 {
		return ""
	}
	return m[1]
}

func signedMediaURL(raw string) bool {
	if len(raw) == 0 || len(raw) > 8192 || strings.ContainsAny(raw, "\r\n\\#") {
		return false
	}
	u, err := url.Parse(raw)
	return err == nil && u.Scheme == "https" && u.User == nil && u.Host == u.Hostname() && mediaHost(u.Host) && u.Path != "" && u.RawQuery != ""
}

func (o *probeOrigin) request(ctx context.Context, id, key, cdn string, media bool) (*http.Response, error) {
	return o.fetch(ctx, id, key, cdn, media, false)
}
func (o *probeOrigin) fetch(ctx context.Context, id, key, cdn string, media, fast bool) (*http.Response, error) {
	if !officialFile.MatchString(id+".mp4") || o.retired.Load() || (o.viaProxy && cdn != "") {
		return nil, invalidRoute
	}
	target := metaOrigin + id
	if media {
		target += "/content"
	}
	if cdn != "" {
		if !media || !signedMediaURL(cdn) {
			return nil, errors.New("untrusted media location")
		}
		target = cdn
	}
	req, e := http.NewRequestWithContext(o.pool.trace(ctx, o.viaProxy), "GET", target, nil)
	if e != nil {
		return nil, e
	}
	if cdn == "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	if media && !fast {
		req.Header.Set("Range", "bytes=0-1")
	}
	req.Header.Set("Accept-Encoding", "identity")
	tr := o.transport
	if fast {
		o.fastOnce.Do(func() {
			o.fast = o.transport.Clone()
			o.fast.HTTP2 = &http.HTTP2Config{MaxReceiveBufferPerStream: 2 << 20}
		})
		if o.retired.Load() || o.fast == nil {
			return nil, invalidRoute
		}
		tr = o.fast
	}
	if o.viaProxy {
		o.pool.count("proxy_requests", 1)
	}
	res, e := tr.RoundTrip(req)
	if e != nil && o.viaProxy {
		var ne net.Error
		// Retry one timed-out idempotent request via the identical proxy.
		// An authentication error, an HTTP response or cancellation is final.
		if res == nil && errors.As(e, &ne) && ne.Timeout() && ctx.Err() == nil && !o.retired.Load() {
			o.pool.count("proxy_retries", 1)
			o.pool.count("proxy_requests", 1)
			res, e = tr.RoundTrip(req.Clone(o.pool.trace(ctx, true)))
		}
		if e != nil {
			o.pool.count("proxy_errors", 1)
		}
	}
	return res, e
}

func (o *probeOrigin) metadata(ctx context.Context, id, key string, p *playPool) (string, int) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	p.count("probe_metadata", 1)
	res, e := o.request(ctx, id, key, "", false)
	if e != nil {
		return "", 0
	}
	defer res.Body.Close()
	if res.StatusCode != 200 {
		return "", res.StatusCode
	}
	var v struct {
		ID, Model, Status string
		Data              struct{ URL string }
	}
	b, e := bounded(res.Body, 256<<10)
	if e != nil || json.Unmarshal(b, &v) != nil || v.ID != id || v.Status != "completed" || v.Model != model {
		return "", 502
	}
	if !o.viaProxy && signedMediaURL(v.Data.URL) {
		return v.Data.URL, 200
	}
	if v.Data.URL != "" {
		p.count("probe_cdn_skipped", 1)
	}
	return "", 200
}

func (o *probeOrigin) media(ctx context.Context, p *playPool, id, key, cdn string) (*http.Response, error) {
	if cdn != "" {
		p.count("probe_cdn", 1)
		p.count("media_gets", 1)
		res, e := o.request(ctx, id, "", cdn, true)
		if e == nil {
			// No second GET after accepting a representation or an explicit denial.
			if res.StatusCode != 301 && res.StatusCode != 302 && res.StatusCode != 307 && res.StatusCode != 308 && res.StatusCode != 405 && res.StatusCode != 501 {
				return res, nil
			}
			res.Body.Close()
		}
		p.count("probe_cdn_skipped", 1)
	}
	p.count("media_gets", 1)
	p.count("probe_content", 1)
	return o.request(ctx, id, key, "", true)
}

func validProbeBody(res, head *http.Response) bool {
	h := res.Header
	typ, _, err := mime.ParseMediaType(h.Get("Content-Type"))
	if err != nil || (typ != "video/mp4" && typ != "application/octet-stream") ||
		(h.Get("Content-Encoding") != "" && !strings.EqualFold(h.Get("Content-Encoding"), "identity")) || res.Uncompressed {
		return false
	}
	for _, name := range []string{"ETag", "Last-Modified"} {
		if head.Header.Get(name) != "" && head.Header.Get(name) != h.Get(name) {
			return false
		}
	}
	if h.Get("Content-Disposition") != "" && videoName(h) != videoName(head.Header) {
		return false
	}
	switch res.StatusCode {
	case 200:
		return res.ContentLength == head.ContentLength && len(h.Values("Content-Range")) == 0
	case 206:
		return res.ContentLength == 2 && len(h.Values("Content-Range")) == 1 &&
			h.Get("Content-Range") == "bytes 0-1/"+strconv.FormatInt(head.ContentLength, 10)
	}
	return false
}

func readPrefix(body io.Reader) ([]byte, error) {
	prefix := make([]byte, 2)
	_, e := io.ReadFull(body, prefix)
	return prefix, e
}
