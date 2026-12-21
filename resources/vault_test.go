// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"crypto/rand"
	"os"
	"path/filepath"
	"sync"
	"testing"
)

func testVault(t *testing.T) *vault {
	t.Helper()
	home := t.TempDir()
	file := filepath.Join(home, "master")
	b := make([]byte, 32)
	if _, err := rand.Read(b); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(file, b, 0400); err != nil {
		t.Fatal(err)
	}
	v, err := openVault(home, file, "site", "alpha.example.com", "beta.example.com")
	if err != nil {
		t.Fatal(err)
	}
	return v
}
func TestVaultAuthenticationAndRestart(t *testing.T) {
	v := testVault(t)
	dir := filepath.Dir(v.file)
	master := filepath.Join(dir, "master")
	old := "fixture-old-credential"
	if err := v.change(func(d *grants) {
		d.Channels[8] = grant{Key: old, Created: 1}
		d.Channels[1] = grant{Key: "fixture-other-credential", Created: 2, Blocked: true}
		d.Task = "fixture-scoped-task-grant"
	}); err != nil {
		t.Fatal(err)
	}
	data, _ := os.ReadFile(v.file)
	if bytes.Contains(data, []byte("fixture")) {
		t.Fatal("plaintext on disk")
	}
	if err := os.WriteFile(filepath.Join(dir, "channel-1.key"), []byte(old), 0400); err != nil {
		t.Fatal(err)
	}
	if v.key(1, dir) != "" || v.key(9, dir) != "" || v.key(8, dir) != old {
		t.Fatal("wrong grant selected")
	}
	load := func(site string) (*vault, error) { return openVault(dir, master, site, v.main, v.compat) }
	fresh, err := load("site")
	if err != nil || fresh.key(8, "") != old || fresh.task("") != v.task("") {
		t.Fatal("restart lost data")
	}
	if _, err = load("another"); err == nil {
		t.Fatal("site binding lost")
	}
	data[len(data)-1] ^= 1
	if err = os.WriteFile(v.file, data, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err = load("site"); err == nil {
		t.Fatal("corrupt vault accepted")
	}
	if err = os.Remove(v.file); err != nil {
		t.Fatal(err)
	}
	if _, err = load("site"); err == nil {
		t.Fatal("silent reset after loss")
	}
}
func TestVaultConcurrencyAndFailedWrite(t *testing.T) {
	v := testVault(t)
	var wg sync.WaitGroup
	for i := int64(1); i <= 12; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if v.change(func(d *grants) { d.Channels[i] = grant{Key: "synthetic-credential", Created: i} }) != nil {
				t.Error("save")
			}
			if v.snapshot().Channels[i].Created != i {
				t.Error("lost authorization")
			}
		}()
	}
	wg.Wait()
	if len(v.snapshot().Channels) != 12 {
		t.Fatal("lost channel")
	}
	v.file = filepath.Join(t.TempDir(), "absent", "test")
	if v.change(func(d *grants) { delete(d.Channels, 1) }) == nil || v.key(1, "") == "" {
		t.Fatal("failed write changed active key")
	}
}
func TestChannelIsolationChecks(t *testing.T) {
	v := testVault(t)
	ch := channelInfo{siteRow: siteRow{ID: 1, Type: 61, BaseURL: "https://api.meta.ai", Setting: `{"task_plugin_key":"meta-muse-video"}`, Settings: `{"plugin_config":{"primary_domain":"alpha.example.com","compat_domain":"beta.example.com"}}`}, Created: 1}
	if !v.official(ch) {
		t.Fatal("fixture rejected")
	}
	for _, mutate := range []func(*channelInfo){
		func(c *channelInfo) { c.Type = 1 }, func(c *channelInfo) { c.Multi.Multi = true }, func(c *channelInfo) { c.Created = 0 },
		func(c *channelInfo) { c.BaseURL += ".example.org" }, func(c *channelInfo) { c.Setting = "{}" }, func(c *channelInfo) { c.Settings = "{}" },
	} {
		x := ch
		mutate(&x)
		if v.official(x) {
			t.Fatal("foreign or multi-key channel accepted")
		}
	}
	for _, s := range []string{"", "sk-downstream-credential", "nap_test_credential", "fixture-1\nfixture-2", "{\"type\":\"plugin_credential\"}"} {
		if validStaticKey(s) {
			t.Fatal("invalid credential accepted")
		}
	}
}
