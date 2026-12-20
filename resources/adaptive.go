// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"io"
	"net/http"
	"time"
)

// Lives only while a small-window response is being read. No token, URL,
// request headers or response body are kept in the completed session.
type upgradeStream func(context.Context, []byte) io.ReadCloser

func (o *probeOrigin) upgrade(channel int64, id string, identity [32]byte, h http.Header, size int64) upgradeStream {
	return func(ctx context.Context, prefix []byte) io.ReadCloser {
		key := o.credential(channel)
		if key == "" || sha256.Sum256([]byte(key)) != identity || ctx.Err() != nil || o.retired.Load() {
			return nil
		}
		p := o.pool
		p.count("media_gets", 1)
		p.count("probe_content", 1)
		at := time.Now()
		defer p.elapsed("switch", at)
		res, err := o.fetch(ctx, id, key, "", true, true)
		if err != nil {
			return nil
		}
		// Check the representation and compare every byte already published.
		// Never splice a replacement with a different version or prefix.
		if res.StatusCode != 200 || !validProbeBody(res, &http.Response{Header: h, ContentLength: size}) {
			res.Body.Close()
			return nil
		}
		replay := make([]byte, len(prefix))
		n, e := io.ReadFull(res.Body, replay)
		p.count("boost_replayed_bytes", int64(n))
		p.count("probe_body_bytes", int64(n))
		p.count("origin_bytes", int64(n))
		if e != nil || !bytes.Equal(replay, prefix) || o.retired.Load() {
			res.Body.Close()
			return nil
		}
		return res.Body
	}
}
