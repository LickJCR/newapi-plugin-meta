// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"database/sql"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestSnapshotWithConcurrentWAL(t *testing.T) {
	root := t.TempDir()
	cache := filepath.Join(root, "cache")
	if err := os.Mkdir(cache, 0700); err != nil {
		t.Fatal(err)
	}
	dbFile := filepath.Join(root, "active.db")
	db, err := sql.Open("sqlite", dbFile)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	db.SetMaxOpenConns(1)
	if _, err = db.Exec(`PRAGMA user_version=1;PRAGMA journal_mode=WAL;PRAGMA wal_autocheckpoint=0;
 CREATE TABLE files(n INTEGER PRIMARY KEY,v BLOB);CREATE TABLE metadata(n INTEGER);
 INSERT INTO files VALUES(1,zeroblob(1500000));INSERT INTO metadata VALUES(1)`); err != nil {
		t.Fatal(err)
	}
	done := make(chan struct{})
	finished := make(chan error, 1)
	go func() {
		for {
			select {
			case <-done:
				finished <- nil
				return
			default:
			}
			_, err := db.Exec("BEGIN;INSERT INTO files(v) VALUES(zeroblob(1024));UPDATE metadata SET n=n+1;COMMIT")
			if err != nil {
				finished <- err
				return
			}
			time.Sleep(time.Millisecond)
		}
	}()
	defer func() {
		close(done)
		if err := <-finished; err != nil {
			t.Error(err)
		}
	}()
	last := 0
	for i := 0; i < 5; i++ {
		var body bytes.Buffer
		if err := onlineSnapshot(context.Background(), dbFile, cache, &body); err != nil {
			t.Fatal(err)
		}
		path := filepath.Join(root, fmt.Sprintf("copy%d.db", i))
		if err := os.WriteFile(path, body.Bytes(), 0600); err != nil {
			t.Fatal(err)
		}
		restored, err := sql.Open("sqlite", "file:"+path+"?immutable=1&mode=ro")
		if err != nil {
			t.Fatal(err)
		}
		var a, b int
		err = restored.QueryRow("SELECT count(*),(select n from metadata) FROM files").Scan(&a, &b)
		var ok string
		if err == nil {
			err = restored.QueryRow("PRAGMA integrity_check").Scan(&ok)
		}
		restored.Close()
		if err != nil || a != b || b < last || ok != "ok" {
			t.Fatalf("inconsistent %d/%d: %s %v", a, b, ok, err)
		}
		last = b
	}
	if last <= 1 {
		t.Fatal("missing committed WAL writes")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if onlineSnapshot(ctx, dbFile, cache, io.Discard) == nil {
		t.Fatal("cancelled snapshot succeeded")
	}
	if onlineSnapshot(context.Background(), filepath.Join(root, "absent"), cache, io.Discard) == nil {
		t.Fatal("created missing database")
	}
	if files, err := os.ReadDir(cache); err != nil || len(files) != 0 {
		t.Fatalf("work directory leaked: %v", err)
	}
}
