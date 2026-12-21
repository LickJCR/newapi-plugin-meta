// SPDX-License-Identifier: MIT
package main

import (
	"crypto/aes"
	"crypto/cipher"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"sync"
)

// The data volume, SQLite and the normal backup contain neither this file nor
// the wrapping key. A lost or invalid sealed file must not resurrect old grants.
type grant struct {
	Key       string
	Created   int64
	Blocked   bool
	HistoryAt int64 `json:",omitempty"`
	Previous  int64
}
type grants struct {
	Channels map[int64]grant
	Task     string
	Deadline int64
	TokenID  int64
}
type vault struct {
	mu           sync.RWMutex
	file         string
	box          cipher.AEAD
	domain       []byte
	main, compat string
	data         grants
}

var badVault = errors.New("Meta independent credential storage unavailable")

const vaultLimit = 8 << 20

func openVault(folder, keyfile, site, main, compat string) (*vault, error) {
	if !domain.MatchString(main) || !domain.MatchString(compat) || main == compat || site == "" {
		return nil, badVault
	}
	info, err := os.Lstat(keyfile)
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0037 != 0 || info.Size() != 32 {
		return nil, badVault
	}
	key, err := os.ReadFile(keyfile)
	if err != nil || len(key) != 32 {
		return nil, badVault
	}
	c, err := aes.NewCipher(key)
	clear(key)
	if err != nil {
		return nil, badVault
	}
	aead, err := cipher.NewGCMWithRandomNonce(c)
	if err != nil {
		return nil, badVault
	}
	v := &vault{file: filepath.Join(folder, "credentials.v1"), box: aead, domain: []byte("meta-v1/" + site + "/" + main + "/" + compat), main: main, compat: compat}
	stat, err := os.Lstat(v.file)
	marker := filepath.Join(folder, "initialized")
	if os.IsNotExist(err) {
		if _, err = os.Lstat(marker); !os.IsNotExist(err) {
			return nil, badVault
		}
		if err = v.save(grants{Channels: map[int64]grant{}}); err != nil {
			return nil, err
		}
		if os.WriteFile(marker, []byte("v1"), 0600) != nil {
			return nil, badVault
		}
		return v, nil
	}
	if err != nil || !stat.Mode().IsRegular() || stat.Mode().Perm()&0077 != 0 || stat.Size() > vaultLimit {
		return nil, badVault
	}
	raw, err := os.ReadFile(v.file)
	if err != nil {
		return nil, badVault
	}
	p, err := v.box.Open(nil, nil, raw, v.domain)
	if err != nil {
		return nil, badVault
	}
	defer clear(p)
	if json.Unmarshal(p, &v.data) != nil || v.data.Channels == nil {
		return nil, badVault
	}
	return v, nil
}

func (v *vault) save(d grants) error {
	plain, e := json.Marshal(d)
	if e != nil || len(plain) > vaultLimit-v.box.Overhead() {
		return badVault
	}
	defer clear(plain)
	sealed := v.box.Seal(nil, nil, plain, v.domain)
	parent := filepath.Dir(v.file)
	dir, e := os.Open(parent)
	if e != nil {
		return badVault
	}
	defer dir.Close()
	f, e := os.CreateTemp(parent, ".sealed-")
	if e != nil {
		return badVault
	}
	defer os.Remove(f.Name())
	if _, e = f.Write(sealed); e == nil {
		e = f.Sync()
	}
	if closeErr := f.Close(); e != nil || closeErr != nil || os.Rename(f.Name(), v.file) != nil {
		return badVault
	}
	v.data = d
	if dir.Sync() != nil {
		return badVault
	}
	return nil
}
func (v *vault) snapshot() grants {
	v.mu.RLock()
	defer v.mu.RUnlock()
	// Updates always replace the entire map.
	return v.data
}
func (v *vault) change(update func(*grants)) error {
	v.mu.Lock()
	defer v.mu.Unlock()
	d := v.data
	d.Channels = make(map[int64]grant, len(v.data.Channels))
	for id, item := range v.data.Channels {
		d.Channels[id] = item
	}
	update(&d)
	return v.save(d)
}
func (v *vault) task(fallback string) string {
	if v != nil {
		if t := v.snapshot().Task; t != "" {
			return t
		}
	}
	if fallback == "" {
		return ""
	}
	return readCredential(fallback)
}
func (v *vault) key(id int64, folder string) string {
	if id <= 0 {
		return ""
	}
	if v != nil {
		if c, found := v.snapshot().Channels[id]; found {
			if c.Blocked {
				return ""
			}
			return c.Key
		}
	}
	if folder == "" {
		return ""
	}
	return readCredential(filepath.Join(folder, fmt.Sprintf("channel-%d.key", id)))
}
func validStaticKey(k string) bool {
	if len(k) < 12 || len(k) > 2048 || strings.HasPrefix(k, "PENDING_") || strings.HasPrefix(k, "nap_") || strings.HasPrefix(k, "sk-") {
		return false
	}
	for _, ch := range k {
		if ch < 33 || ch > 126 || strings.ContainsRune("{}[]\"\\,", ch) {
			return false
		}
	}
	return true
}
func strictBody(b []byte, x any) bool {
	dec := json.NewDecoder(strings.NewReader(string(b)))
	dec.DisallowUnknownFields()
	return dec.Decode(x) == nil && dec.Decode(&struct{}{}) == io.EOF
}
